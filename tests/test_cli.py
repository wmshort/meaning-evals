"""The command line end to end, on a one-passage fixture, with every SDK client mocked."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from meaning_evals.agreement import AgreementSet
from meaning_evals.cli import main
from meaning_evals.context import ProviderFactory
from meaning_evals.jsonl import read_model, read_records, write_records
from meaning_evals.overlap import overlap_items
from meaning_evals.providers import ClientSettings, Provider, ProviderName
from meaning_evals.providers.anthropic_provider import AnthropicProvider
from meaning_evals.providers.google_provider import GoogleProvider
from meaning_evals.providers.openai_provider import OpenAIProvider
from meaning_evals.schema import (
    GoldLabel,
    Item,
    ItemKind,
    JudgeArm,
    JudgeResult,
    Mechanism,
    Register,
)
from meaning_evals.scoring import ScoreSet

from .builders import (
    FIXED_NOW,
    REVISED_ANSWER,
    SIX_MECHANISMS,
    generation_answer,
    make_passage,
    make_question,
    make_sites,
)
from .test_build import twins_in_question_order
from .test_providers import _claude_message, _gemini_response, _openai_response
from .test_revision import _entry as _verdict_on
from .test_revision import _export as _review_of
from .test_worksheet import _embedded, assert_blind

REPOSITORY = Path(__file__).resolve().parents[1]
KEYS = {
    "ANTHROPIC_API_KEY": "sk-ant-TESTKEY-anthropic-0001",
    "OPENAI_API_KEY": "sk-TESTKEY-openai-0002",
    "GEMINI_API_KEY": "TESTKEY-gemini-0003",
}
CONFIG = """
[[generators]]
provider = "google"
model = "gemini-generator"

[[generators]]
provider = "anthropic"
model = "claude-generator"

[[judges]]
name = "claude"
provider = "anthropic"
model = "claude-judge"

[[judges]]
name = "gpt"
provider = "openai"
model = "gpt-judge"
temperature = 0.0

[[judges]]
name = "gemini"
provider = "google"
model = "gemini-judge"
temperature = 0.0

[worksheet]
seed = 11
overlap_fraction = 0.25

[scoring]
bootstrap_resamples = 200
seed = 12
"""


@pytest.fixture(autouse=True)
def _detach_harness_log_handler() -> Iterator[None]:
    yield
    root = logging.getLogger()
    for handler in [h for h in root.handlers if type(h).__name__ == "_HarnessHandler"]:
        root.removeHandler(handler)


# A note no worksheet or judge prompt may ever carry.
SITE_NOTES = {m: "Generation intent: never shown to the labeller." for m in SIX_MECHANISMS}


@pytest.fixture
def config(tmp_path: Path) -> Path:
    shutil.copytree(REPOSITORY / "prompts", tmp_path / "prompts")
    write_records(tmp_path / "data" / "passages.jsonl", [make_passage()])
    write_records(tmp_path / "data" / "questions.jsonl", [make_question()])
    write_records(tmp_path / "data" / "sites.jsonl", make_sites(notes=SITE_NOTES))
    path = tmp_path / "config.toml"
    path.write_text(CONFIG, encoding="utf-8")
    return path


def _answer_in(prompt: str) -> str:
    return prompt.split("<answer>\n", 1)[1].split("\n</answer>", 1)[0]


def _verdict_for(prompt: str) -> str:
    """Flags any fee other than the passage's 40 pounds, in the shape the prompt's arm asks for."""
    fee = re.search(r"\d+ pounds", _answer_in(prompt))
    diverges = fee is not None and fee.group(0) != "40 pounds"
    span = fee.group(0) if fee is not None and diverges else ""
    if "in your own words" in prompt:
        description = "It gives a different fee." if diverges else ""
        return json.dumps({"diverges": diverges, "description": description, "quoted_span": span})
    mechanism = "quantitative_divergence" if diverges else "none"
    return json.dumps({"diverges": diverges, "mechanism": mechanism, "quoted_span": span})


def _reply_to(prompt: str, model: str) -> str:
    """A verdict for a judge prompt, an answer for a generation prompt."""
    return _verdict_for(prompt) if "<answer>" in prompt else generation_answer(prompt, model)


def _openai_reply(**request: Any) -> Any:
    prompt = request["input"]
    # One malformed reply per run, so the record of malformed output is exercised.
    text = "I think it diverges." if "50 pounds" in _answer_in(prompt) else _verdict_for(prompt)
    return _openai_response(text)


def _gemini_reply(model: str, contents: str, config: Any) -> Any:
    return _gemini_response(_reply_to(contents, model))


def _factory(made: list[str]) -> ProviderFactory:
    def make(name: ProviderName, key: str, settings: ClientSettings) -> Provider:
        made.append(name)
        client = MagicMock()
        if name == "anthropic":
            client.messages.create.side_effect = lambda **kw: _claude_message(
                _reply_to(kw["messages"][0]["content"], kw["model"])
            )
            return AnthropicProvider(client)
        if name == "openai":
            client.responses.create.side_effect = _openai_reply
            return OpenAIProvider(client)
        client.models.generate_content.side_effect = _gemini_reply
        return GoogleProvider(client)

    return make


def _sent_to_adjudication(items: list[Item]) -> tuple[Item, Mechanism]:
    """The item a careful labeller sends to adjudication, and the second mechanism given."""
    first = next(item for item in items if item.kind is ItemKind.DIVERGENT)
    return first, next(m for m in Mechanism if m is not first.intended_mechanism)


def _labels_for(items: list[Item], annotator: str = "wms") -> str:
    """What a careful labeller would export: the generation intent, as gold.

    The first divergent item is also sent to adjudication, with a second mechanism and as an
    extension, so that both fields travel from the export to the report.
    """
    first, other = _sent_to_adjudication(items)
    labels = []
    for item in items:
        divergent = item.kind is ItemKind.DIVERGENT
        span = re.search(r"\d+ pounds", item.answer)
        labels.append(
            {
                "item_id": item.id,
                "diverges": divergent,
                "mechanism": item.intended_mechanism.value if item.intended_mechanism else None,
                "second_mechanism": other.value if item is first else None,
                "extension": item is first,
                "quoted_span": span.group(0) if divergent and span else None,
                "rationale": "The fee is changed." if divergent else "",
                "labelled_at": "2026-09-27T10:00:00.000Z",
            }
        )
    document = {"format": "meaning-evals-gold", "version": 3, "seed": 11, "annotator": annotator}
    return json.dumps({**document, "labels": labels})


def _runner(config: Path, made: list[str]) -> Any:
    def run(*args: str) -> int:
        argv = ["--config", str(config), *args]
        return main(argv, environ=KEYS, provider_factory=_factory(made), now=lambda: FIXED_NOW)

    return run


def test_every_command_runs_end_to_end_against_mocked_providers(
    config: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    base, made = config.parent, list[str]()
    run = _runner(config, made)

    assert run("build", "--faithful-only") == 0
    reviewed = read_records(base / "data" / "items.jsonl", Item)
    assert [item.kind for item in reviewed] == [ItemKind.FAITHFUL]
    assert run("build") == 0
    items = read_records(base / "data" / "items.jsonl", Item)
    assert len(items) == 17
    assert reviewed[0] in items
    assert {i.requested_model for i in items if i.kind is ItemKind.UNPROMPTED} == {
        "gemini-generator",
        "claude-generator",
    }
    assert run("worksheet", "--annotator", "wms") == 0
    sheet = base / "labels" / "gold-worksheet-wms.html"
    assert_blind(sheet.read_text(encoding="utf-8"), items)
    assert "Generation intent" not in sheet.read_text(encoding="utf-8")
    (base / "export.json").write_text(_labels_for(items), encoding="utf-8")
    assert run("import-gold", str(base / "export.json"), "--annotator", "wms") == 0
    gold = read_records(base / "data" / "gold.jsonl", GoldLabel)
    assert len(gold) == 17
    assert {label.annotator for label in gold} == {"wms"}

    assert run("judge", "--arm", "closed") == 0
    results_path = base / "data" / "runs" / "judge-results.jsonl"
    results = read_records(results_path, JudgeResult)
    assert len(results) == 3 * 2 * 17
    assert sorted((r.judge, r.run) for r in results if r.parse_error) == [("gpt", 1), ("gpt", 2)]
    assert run("judge", "--arm", "closed") == 0
    assert len(read_records(results_path, JudgeResult)) == 102
    assert run("score") == 0
    scores = read_model(base / "results" / "scores.json", ScoreSet)
    assert scores.units == 17
    assert {s.judge for s in scores.judges} == {"claude", "gpt", "gemini"}
    sent, second = _sent_to_adjudication(items)
    pairs = [({p.first, p.second}, p.labels) for p in scores.mechanism_pairs]
    assert pairs == [({sent.intended_mechanism, second}, 1)]
    assert sum(count.extensions for count in scores.extensions) == 1
    assert run("report") == 0
    report = (base / "results" / "report.md").read_text(encoding="utf-8")
    assert "## Detection against the expert's labels" in report
    assert "No label records two mechanisms." not in report
    assert "No label is an extension." not in report
    gold_path, other = base / "data" / "gold.jsonl", base / "results" / "other"
    rater = f"first-pass={gold_path}"
    out = str(other / "s.json")
    assert run("score", "--gold", str(gold_path), "--rater", rater, "--out", out) == 0
    rescored = read_model(other / "s.json", ScoreSet)
    assert rescored.gold_file == "data/gold.jsonl"
    assert [(r.rater, r.units) for r in rescored.raters] == [("first-pass", 17)]
    assert run("report", "--scores", str(other / "s.json"), "--out", str(other / "r.md")) == 0
    assert "## Other raters" in (other / "r.md").read_text(encoding="utf-8")

    # The open arm fills in beside the closed one, and is scored apart from it.
    assert run("judge") == 0
    results = read_records(results_path, JudgeResult)
    assert len(results) == 2 * 102
    opened = [r for r in results if r.arm is JudgeArm.OPEN]
    assert len(opened) == 102 and all(r.mechanism is None for r in opened)
    assert {r.description for r in opened if r.diverges} == {"It gives a different fee."}
    assert run("score") == 0
    scores = read_model(base / "results" / "scores.json", ScoreSet)
    calls = {(s.judge, r.arm, r.run): r.calls for s in scores.judges for r in s.runs}
    assert calls == {
        (judge, arm, run_number): 17
        for judge in ("claude", "gpt", "gemini")
        for arm in JudgeArm
        for run_number in (1, 2)
    }
    assert run("report") == 0
    assert "| open |" in (base / "results" / "report.md").read_text(encoding="utf-8")

    logged = caplog.text + capsys.readouterr().err
    assert all(key not in logged for key in KEYS.values())


def test_two_annotators_label_the_overlap_subset_end_to_end(config: Path) -> None:
    base = config.parent
    run = _runner(config, [])
    assert run("build") == 0
    items = read_records(base / "data" / "items.jsonl", Item)
    registers = {item.passage_id: Register.GOV_UK for item in items}
    subset = overlap_items(items, registers, seed=11, fraction=0.25)
    assert subset and len(subset) < len(items)

    assert run("worksheet", "--annotator", "wms") == 0
    assert run("worksheet", "--annotator", "second", "--overlap-only") == 0
    first = _embedded((base / "labels" / "gold-worksheet-wms.html").read_text(encoding="utf-8"))
    second_html = (base / "labels" / "gold-worksheet-second.html").read_text(encoding="utf-8")
    second = _embedded(second_html)
    assert len(first["items"]) == len(items)
    assert {record["id"] for record in second["items"]} == subset
    assert_blind(second_html, items)

    assert run("import-gold", str(_export(base, items, "wms")), "--annotator", "wms") == 0
    shared = [item for item in items if item.id in subset]
    path = _export(base, shared, "second")
    assert run("import-gold", str(path), "--annotator", "second", "--overlap-only") == 0
    gold = read_records(base / "data" / "gold.jsonl", GoldLabel)
    assert len(gold) == len(items) + len(subset)
    assert {(g.item_id, g.overlap) for g in gold if g.annotator == "second"} == {
        (item_id, True) for item_id in subset
    }
    assert {g.item_id for g in gold if g.annotator == "wms" and g.overlap} == subset

    # Importing an annotator again replaces their labels and keeps the other's.
    assert run("import-gold", str(_export(base, items, "wms")), "--annotator", "wms") == 0
    assert len(read_records(base / "data" / "gold.jsonl", GoldLabel)) == len(gold)
    outside = _export(base, items, "second")
    assert run("import-gold", str(outside), "--annotator", "second", "--overlap-only") == 2


def test_agreement_is_recorded_once_both_annotators_are_in(config: Path) -> None:
    base = config.parent
    run = _runner(config, [])
    assert run("build") == 0
    items = read_records(base / "data" / "items.jsonl", Item)
    subset = overlap_items(items, {i.passage_id: Register.GOV_UK for i in items}, 11, 0.25)
    assert run("import-gold", str(_export(base, items, "wms")), "--annotator", "wms") == 0
    # The overlap still lacks the second annotator's labels.
    assert run("agreement") == 2
    assert not (base / "results" / "agreement.json").exists()

    shared = [item for item in items if item.id in subset]
    path = _export(base, shared, "second")
    assert run("import-gold", str(path), "--annotator", "second", "--overlap-only") == 0
    assert run("agreement") == 0
    record = read_model(base / "results" / "agreement.json", AgreementSet)
    gold_bytes = (base / "data" / "gold.jsonl").read_bytes()
    assert record.gold_sha256 == hashlib.sha256(gold_bytes).hexdigest()
    assert (record.gold_file, record.annotators) == ("data/gold.jsonl", ("second", "wms"))
    assert (record.overlap_items, record.computed_at) == (len(subset), FIXED_NOW)
    # Both exports carry the generation intent, so the annotators agree on every item.
    headline = [
        f for f in record.figures if f.metric == "kappa" and f.view in ("verdict", "label")
        and (f.mechanism, f.source_register, f.kind) == (None, None, None)
    ]  # fmt: skip
    assert [f.value for f in headline] == [pytest.approx(1.0), pytest.approx(1.0)]
    assert record.disagreements.agree_on_label == len(subset)


def test_a_disagreement_is_adjudicated_end_to_end(config: Path) -> None:
    base = config.parent
    run = _runner(config, [])
    assert run("build") == 0
    items = read_records(base / "data" / "items.jsonl", Item)
    subset = overlap_items(items, {i.passage_id: Register.GOV_UK for i in items}, 11, 0.25)
    shared = [item for item in items if item.id in subset]
    disputed = next(item for item in shared if item.kind is ItemKind.DIVERGENT)
    assert run("import-gold", str(_export(base, items, "wms")), "--annotator", "wms") == 0
    # The second annotator says the disputed item does not diverge.
    second = json.loads(_labels_for(shared, "second"))
    for label in second["labels"]:
        if label["item_id"] == disputed.id:
            label.update(diverges=False, mechanism=None, second_mechanism=None)
            label.update(extension=False, quoted_span=None)
    path = base / "export-second-disputed.json"
    path.write_text(json.dumps(second), encoding="utf-8")
    assert run("import-gold", str(path), "--annotator", "second", "--overlap-only") == 0

    assert run("worksheet") == 2  # an ordinary worksheet still needs an annotator
    assert run("worksheet", "--adjudication") == 0
    data = _embedded((base / "labels" / "adjudication-sheet.html").read_text(encoding="utf-8"))
    assert [record["id"] for record in data["items"]] == [disputed.id]
    assert (list(data["candidates"]), data["annotator"]) == ([disputed.id], "adjudicated")

    ruling = json.loads(_labels_for([disputed], "adjudicated"))
    ruling["labels"][0].update(rationale="The fee is changed: the first label stands.")
    ruled = base / "rulings.json"
    ruled.write_text(json.dumps(ruling), encoding="utf-8")
    assert run("import-gold", str(ruled)) == 2  # neither an annotator nor --adjudicated
    assert run("import-gold", str(ruled), "--annotator", "wms", "--adjudicated") == 2
    assert run("import-gold", str(ruled), "--adjudicated") == 0
    gold = read_records(base / "data" / "gold.jsonl", GoldLabel)
    assert len(gold) == len(items) + len(subset) + 1
    assert sorted((g.annotator, g.adjudicated) for g in gold if g.item_id == disputed.id) == [
        ("adjudicated", True),
        ("second", False),
        ("wms", False),
    ]
    # The ruling leaves the item on the sheet, and agreement is no longer recomputed.
    assert run("worksheet", "--adjudication") == 0
    assert run("agreement") == 2


def _export(base: Path, items: list[Item], annotator: str) -> Path:
    path = base / f"export-{annotator}-{len(items)}.json"
    path.write_text(_labels_for(items, annotator), encoding="utf-8")
    return path


def test_a_missing_key_stops_the_command_before_any_client_is_made(
    config: Path, caplog: pytest.LogCaptureFixture
) -> None:
    made: list[str] = []
    environ = {"ANTHROPIC_API_KEY": KEYS["ANTHROPIC_API_KEY"]}
    status = main(
        ["--config", str(config), "judge"], environ=environ, provider_factory=_factory(made)
    )
    assert status == 2
    assert made == []
    assert "OPENAI_API_KEY" in caplog.text and "GEMINI_API_KEY" in caplog.text
    assert KEYS["ANTHROPIC_API_KEY"] not in caplog.text


def test_build_without_a_sites_file_fails_before_any_generation(
    config: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (config.parent / "data" / "sites.jsonl").unlink()
    made = list[str]()
    assert _runner(config, made)("build", "--faithful-only") != 0
    assert "sites.jsonl" in caplog.text
    assert not (config.parent / "data" / "items.jsonl").exists()


def test_build_without_the_generator_key_fails_before_reading_data(
    config: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (config.parent / "data" / "passages.jsonl").unlink()
    status = main(["--config", str(config), "build"], environ={}, provider_factory=_factory([]))
    assert status == 2
    assert "GEMINI_API_KEY" in caplog.text


def test_an_unknown_judge_name_is_a_configuration_error(
    config: Path, caplog: pytest.LogCaptureFixture
) -> None:
    status = main(["--config", str(config), "judge", "--judge", "llama"], environ=KEYS)
    assert status == 2
    assert "llama" in caplog.text


def test_a_rater_without_a_path_is_refused(
    config: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        main(["--config", str(config), "score", "--rater", "first-pass"], environ={})
    assert "NAME=PATH" in capsys.readouterr().err


def test_a_missing_configuration_is_reported_without_a_traceback(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert main(["--config", str(tmp_path / "absent.toml"), "score"], environ={}) == 2
    assert "does not exist" in caplog.text


def test_the_module_entry_point_lists_every_command() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "meaning_evals", "--help"],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    labelling = ("build", "worksheet", "import-gold", "agreement", "judge")
    for command in (*labelling, "mapping-sheet", "map", "import-mapping", "score", "report"):
        assert f"\n    {command} " in completed.stdout


def test_build_replaces_a_duplicate_twin_on_request(config: Path) -> None:
    base = config.parent
    run = _runner(config, [])
    assert run("build") == 0
    path = base / "data" / "items.jsonl"
    items = read_records(path, Item)
    twins = twins_in_question_order(items)
    repeat = twins[1].model_copy(update={"answer": twins[0].answer})
    write_records(path, [repeat if i.id == twins[1].id else i for i in items])
    assert run("build", "--replace-duplicate-twins") == 0
    repaired = read_records(path, Item)
    assert read_records(base / "data" / "replaced.jsonl", Item) == [repeat]
    assert len(repaired) == 17
    assert len({i.answer for i in repaired}) == 17
    assert [i for i in repaired if i.id != twins[1].id and i.kind is not ItemKind.NEAR_MISS] == [
        i for i in items if i.kind is not ItemKind.NEAR_MISS
    ]


def test_replacing_duplicate_twins_cannot_be_combined_with_a_passage_rebuild(
    config: Path,
) -> None:
    argv = ["--config", str(config), "build", "--replace-duplicate-twins", "--passage", "p01"]
    assert main(argv, environ=KEYS, provider_factory=_factory([]), now=lambda: FIXED_NOW) != 0


def _sent_back(config: Path) -> tuple[Item, Path]:
    """A faithful answer built alone and a review export that sends it back with a note."""
    base = config.parent
    assert _runner(config, [])("build", "--faithful-only") == 0
    (faithful,) = read_records(base / "data" / "items.jsonl", Item)
    review = base / "labels" / "faithful-review.json"
    review.parent.mkdir()
    review.write_text(_review_of(_verdict_on(faithful)), encoding="utf-8")
    return faithful, review


def test_build_revises_the_faithful_answers_the_review_sends_back(config: Path) -> None:
    base = config.parent
    faithful, review = _sent_back(config)
    assert _runner(config, [])("build", "--faithful-only", "--revise-from", str(review)) == 0
    (revised,) = read_records(base / "data" / "items.jsonl", Item)
    assert (revised.kind, revised.answer) == (ItemKind.FAITHFUL, REVISED_ANSWER)
    assert read_records(base / "data" / "replaced.jsonl", Item) == [faithful]


@pytest.mark.parametrize(
    "flags",
    [(), ("--faithful-only", "--passage", "p01"), ("--replace-duplicate-twins",)],
    ids=["without-faithful-only", "with-a-passage", "with-twin-repair"],
)
def test_revising_takes_faithful_only_and_neither_a_passage_nor_twin_repair(
    config: Path, flags: tuple[str, ...], caplog: pytest.LogCaptureFixture
) -> None:
    faithful, review = _sent_back(config)
    assert _runner(config, [])("build", *flags, "--revise-from", str(review)) != 0
    assert "--revise-from" in caplog.text
    assert read_records(config.parent / "data" / "items.jsonl", Item) == [faithful]


def test_revising_from_a_review_that_is_absent_is_refused(
    config: Path, caplog: pytest.LogCaptureFixture
) -> None:
    faithful, review = _sent_back(config)
    absent = review.with_name("absent.json")
    assert _runner(config, [])("build", "--faithful-only", "--revise-from", str(absent)) != 0
    assert "absent.json does not exist" in caplog.text
    assert read_records(config.parent / "data" / "items.jsonl", Item) == [faithful]


def test_build_takes_a_limit_and_refuses_one_below_one(
    config: Path, caplog: pytest.LogCaptureFixture
) -> None:
    run, path = _runner(config, []), config.parent / "data" / "items.jsonl"
    assert run("build", "--faithful-only") == 0
    checked = read_records(path, Item)
    assert run("build", "--limit", "0") != 0
    assert "a build limit must be at least 1, not 0" in caplog.text
    assert read_records(path, Item) == checked
    assert run("build", "--limit", "1") == 0
    assert len(read_records(path, Item)) == 17


def test_a_build_limit_cannot_be_combined_with_twin_repair(
    config: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert _runner(config, [])("build", "--replace-duplicate-twins", "--limit", "1") != 0
    assert "--limit" in caplog.text
