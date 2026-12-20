"""The mapping commands end to end over invented judge results, with the mapper mocked.

What is tested: the order in which the files are made, what each command refuses, and that
nothing a command logs or puts on the sheet says what the mapper chose.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from meaning_evals.cli import main
from meaning_evals.jsonl import read_model, read_records, write_records
from meaning_evals.naming import Naming
from meaning_evals.providers import ClientSettings, Provider, ProviderName
from meaning_evals.schema import DescriptionMapping, ItemKind, JudgeArm, Mechanism
from meaning_evals.scoring import ScoreSet

from .builders import (
    FIXED_NOW,
    ScriptedProvider,
    make_gold,
    make_item,
    make_passage,
    make_result,
)
from .test_cli import CONFIG, KEYS, _detach_harness_log_handler  # noqa: F401 - a fixture
from .test_cli import REPOSITORY as REPOSITORY
from .test_mapping_sheet import _data

JUDGES = ("claude", "gpt", "gemini")
SETTINGS = """
mapper = "mapper-model"
sample_per_judge = 2
workers = 2

[[candidates]]
provider = "google"
model = "mapper-model"
"""


@pytest.fixture
def config(tmp_path: Path) -> Path:
    (tmp_path / "prompts").symlink_to(REPOSITORY / "prompts")
    path = tmp_path / "config.toml"
    path.write_text(CONFIG, encoding="utf-8")
    (tmp_path / "mapping.toml").write_text(SETTINGS, encoding="utf-8")
    results = [
        make_result(
            f"p{n:02d}-x",
            judge,
            1,
            True,
            arm=JudgeArm.OPEN,
            description=f"{judge} on {n}",
            span="a span",
        )
        for n in range(6)
        for judge in JUDGES
    ]
    write_records(tmp_path / "data" / "runs" / "judge-results.jsonl", results)
    return path


class _Run:
    def __init__(self, config: Path) -> None:
        self.config = config
        self.base = config.parent
        self.mapper = ScriptedProvider(lambda _: '{"mechanism": "scope_shift"}')
        self.made: list[str] = []

    def __call__(self, *args: str, environ: dict[str, str] = KEYS) -> int:
        def factory(name: ProviderName, key: str, settings: ClientSettings) -> Provider:
            self.made.append(name)
            return self.mapper

        argv = ["--config", str(self.config), *args]
        return main(argv, environ=environ, provider_factory=factory, now=lambda: FIXED_NOW)

    def mappings(self) -> list[DescriptionMapping]:
        return read_records(self.base / "data" / "mappings.jsonl", DescriptionMapping)

    def export(self, choice: str = "none") -> Path:
        data = _data((self.base / "labels" / "mapping-sheet.html").read_text(encoding="utf-8"))
        document: dict[str, Any] = {k: data[k] for k in ("format", "version", "seed", "annotator")}
        document["mappings"] = [
            {"id": card["id"], "choice": choice, "mapped_at": "2026-12-20T10:00:00.000Z"}
            for card in data["cards"]
        ]
        path = self.base / "export.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path


def test_the_sheet_the_run_and_the_import_fill_one_file(
    config: Path, caplog: pytest.LogCaptureFixture
) -> None:
    run = _Run(config)
    assert run("mapping-sheet", "--annotator", "a1") == 0
    assert run("map") == 0
    assert run.made == ["google"]
    assert Counter(m.rater for m in run.mappings()) == {"mapper-model": 18}
    assert run("map") == 0
    assert len(run.mapper.requests) == 18
    assert "scope_shift" not in caplog.text

    assert run("import-mapping", str(run.export()), "--annotator", "a1") == 0
    assert Counter(m.rater for m in run.mappings()) == {"mapper-model": 18, "a1": 6}
    own = [m for m in run.mappings() if m.rater == "a1"]
    assert Counter(m.judge for m in own) == dict.fromkeys(JUDGES, 2)
    assert len({m.item_id for m in own}) == 6


def test_a_second_import_replaces_the_annotators_first_and_leaves_the_mappers(
    config: Path,
) -> None:
    run = _Run(config)
    assert run("mapping-sheet", "--annotator", "a1") == 0
    assert run("map") == 0
    for choice in ("none", "hedge_deletion"):
        assert run("import-mapping", str(run.export(choice)), "--annotator", "a1") == 0
    assert Counter((m.rater, m.choice) for m in run.mappings()) == {
        ("mapper-model", Mechanism.SCOPE_SHIFT): 18,
        ("a1", Mechanism.HEDGE_DELETION): 6,
    }


def test_the_sheet_is_the_same_before_and_after_the_run(config: Path) -> None:
    run = _Run(config)
    sheet = config.parent / "labels" / "mapping-sheet.html"
    assert run("mapping-sheet", "--annotator", "a1") == 0
    before = sheet.read_bytes()
    assert run("map") == 0
    assert run("mapping-sheet", "--annotator", "a1") == 0
    assert sheet.read_bytes() == before


def test_mapping_needs_a_chosen_mapper_and_its_key(
    config: Path, caplog: pytest.LogCaptureFixture
) -> None:
    run = _Run(config)
    assert run("map", environ={}) == 2
    assert "GEMINI_API_KEY" in caplog.text
    settings = config.parent / "mapping.toml"
    settings.write_text(SETTINGS.replace('mapper = "mapper-model"\n', ""), encoding="utf-8")
    assert run("map") == 2
    assert "no mapper is chosen" in caplog.text
    assert run.made == []


def test_an_import_under_a_models_name_or_from_no_file_is_refused(
    config: Path, caplog: pytest.LogCaptureFixture
) -> None:
    run = _Run(config)
    assert run("mapping-sheet", "--annotator", "mapper-model") == 0
    assert run("import-mapping", str(run.export()), "--annotator", "mapper-model") == 2
    assert "is a candidate mapper, not a person's name" in caplog.text
    assert run("import-mapping", str(config.parent / "absent.json"), "--annotator", "a1") == 2
    assert "cannot read the export" in caplog.text
    assert not (config.parent / "data" / "mappings.jsonl").exists()


def test_score_reads_the_mappings_only_once_the_experts_are_in(config: Path) -> None:
    run, data = _Run(config), config.parent / "data"
    write_records(data / "passages.jsonl", [make_passage()])
    ids = [f"p{n:02d}-x" for n in range(6)]
    write_records(data / "items.jsonl", [make_item(i, ItemKind.UNPROMPTED) for i in ids])
    gold = [make_gold(i, True, Mechanism.SCOPE_SHIFT, "span", annotator="a1") for i in ids]
    write_records(data / "gold.jsonl", gold)

    def naming() -> Naming | None:
        assert run("score") == 0
        return read_model(config.parent / "results" / "scores.json", ScoreSet).naming

    assert run("mapping-sheet", "--annotator", "a1") == 0
    assert run("map") == 0
    assert naming() is None
    assert run("import-mapping", str(run.export("scope_shift")), "--annotator", "a1") == 0
    scored = naming()
    assert scored is not None
    assert (scored.mapper, scored.checked_by, scored.descriptions) == ("mapper-model", "a1", 18)
    assert scored.agreement[0].same.value == 1.0
