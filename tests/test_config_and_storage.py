from __future__ import annotations

from pathlib import Path

import pytest

from meaning_evals.config import Layout, load_mapping_settings, load_settings
from meaning_evals.errors import ConfigError, DataError
from meaning_evals.jsonl import append_record, read_records, write_records
from meaning_evals.schema import ItemKind, JudgeArm, Passage

from .builders import make_item, make_passage

REPOSITORY = Path(__file__).resolve().parents[1]

MINIMAL = """
[[generators]]
provider = "google"
model = "generator-model"

[[judges]]
name = "claude"
provider = "anthropic"
model = "judge-model"

[worksheet]
seed = 1

[scoring]
seed = 2
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_shipped_configuration_is_valid_and_names_three_judges() -> None:
    settings = load_settings(REPOSITORY / "config.toml")
    assert [(judge.name, judge.provider) for judge in settings.judges] == [
        ("claude", "anthropic"),
        ("gpt", "openai"),
        ("gemini", "google"),
    ]
    assert [(g.provider, g.model) for g in settings.generators] == [
        ("google", "gemini-3.8-flash"),
        ("anthropic", "claude-sonnet-5-5"),
    ]
    judged = {judge.model for judge in settings.judges}
    assert [g.model for g in settings.generators if g.model not in judged] == ["claude-sonnet-5-5"]
    assert settings.judging.runs == 2
    assert settings.judging.arms == (JudgeArm.CLOSED, JudgeArm.OPEN)
    assert settings.worksheet.overlap_fraction == 0.25
    assert settings.scoring.bootstrap_resamples == 10_000


def test_minimal_configuration_takes_the_documented_defaults(tmp_path: Path) -> None:
    settings = load_settings(_write(tmp_path, MINIMAL))
    assert settings.judges[0].temperature is None
    assert settings.requests.timeout_seconds == 120.0
    assert settings.requests.max_attempts == 4
    assert settings.judging.arms == (JudgeArm.CLOSED, JudgeArm.OPEN)
    assert settings.worksheet.overlap_fraction == 0.25
    layout = Layout.resolve(settings.paths, tmp_path)
    assert layout.items == tmp_path / "data" / "items.jsonl"
    assert layout.replaced == tmp_path / "data" / "replaced.jsonl"
    assert layout.sites == tmp_path / "data" / "sites.jsonl"
    assert layout.judge_results == tmp_path / "data" / "runs" / "judge-results.jsonl"
    assert layout.worksheet == tmp_path / "labels" / "gold-worksheet.html"


def test_missing_configuration_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="does not exist"):
        load_settings(tmp_path / "absent.toml")


def test_invalid_toml_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not valid TOML"):
        load_settings(_write(tmp_path, "[generator"))


def test_duplicate_judge_names_are_rejected(tmp_path: Path) -> None:
    doubled = MINIMAL + '\n[[judges]]\nname = "claude"\nprovider = "openai"\nmodel = "m"\n'
    with pytest.raises(ConfigError, match="unique"):
        load_settings(_write(tmp_path, doubled))


SECOND_GENERATOR = """
[[generators]]
provider = "openai"
model = "{model}"
"""


def test_a_configuration_whose_every_generator_also_judges_is_rejected(tmp_path: Path) -> None:
    text = MINIMAL.replace('model = "generator-model"', 'model = "judge-model"')
    with pytest.raises(ConfigError, match="no judge uses"):
        load_settings(_write(tmp_path, text))
    both = text + SECOND_GENERATOR.format(model="judge-model-2")
    both += '\n[[judges]]\nname = "second"\nprovider = "openai"\nmodel = "judge-model-2"\n'
    with pytest.raises(ConfigError, match="no judge uses"):
        load_settings(_write(tmp_path, both))


def test_one_generator_outside_the_judging_panel_is_enough(tmp_path: Path) -> None:
    text = MINIMAL + SECOND_GENERATOR.format(model="judge-model")
    settings = load_settings(_write(tmp_path, text))
    assert [g.model for g in settings.generators] == ["generator-model", "judge-model"]


def test_two_generators_of_the_same_model_are_rejected(tmp_path: Path) -> None:
    text = MINIMAL + SECOND_GENERATOR.format(model="generator-model")
    with pytest.raises(ConfigError, match="distinct"):
        load_settings(_write(tmp_path, text))


def test_a_configuration_without_a_generator_is_rejected(tmp_path: Path) -> None:
    text = MINIMAL.replace('[[generators]]\nprovider = "google"\nmodel = "generator-model"\n', "")
    with pytest.raises(ConfigError, match="generators"):
        load_settings(_write(tmp_path, text))


@pytest.mark.parametrize(
    ("arms", "reason"),
    [('["closed", "closed"]', "once"), ("[]", "at least one"), ('["blind"]', "arms")],
)
def test_judging_arms_must_be_known_distinct_and_present(
    tmp_path: Path, arms: str, reason: str
) -> None:
    text = MINIMAL + f"\n[judging]\narms = {arms}\n"
    with pytest.raises(ConfigError, match=reason):
        load_settings(_write(tmp_path, text))


@pytest.mark.parametrize("fraction", ["0.0", "1.5"])
def test_an_overlap_fraction_outside_zero_to_one_is_rejected(tmp_path: Path, fraction: str) -> None:
    text = MINIMAL.replace("seed = 1\n", f"seed = 1\noverlap_fraction = {fraction}\n")
    with pytest.raises(ConfigError, match="overlap_fraction"):
        load_settings(_write(tmp_path, text))


def test_unknown_provider_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="provider"):
        load_settings(_write(tmp_path, MINIMAL.replace('"anthropic"', '"mistral"')))


def test_minimal_configuration_sets_no_effort(tmp_path: Path) -> None:
    assert load_settings(_write(tmp_path, MINIMAL)).judges[0].effort is None


def test_an_unknown_effort_level_is_rejected(tmp_path: Path) -> None:
    text = MINIMAL.replace('model = "judge-model"', 'model = "judge-model"\neffort = "extreme"')
    with pytest.raises(ConfigError, match="effort"):
        load_settings(_write(tmp_path, text))


def test_effort_on_a_google_model_is_rejected(tmp_path: Path) -> None:
    text = MINIMAL.replace(
        'model = "generator-model"', 'model = "generator-model"\neffort = "high"'
    )
    with pytest.raises(ConfigError, match="effort is not supported for google"):
        load_settings(_write(tmp_path, text))


def test_records_round_trip_through_a_jsonl_file(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "items.jsonl"
    items = [make_item("a", ItemKind.FAITHFUL), make_item("b", ItemKind.FAITHFUL)]
    write_records(path, items)
    assert read_records(path, type(items[0])) == items
    append_record(path, make_item("c", ItemKind.FAITHFUL))
    assert [item.id for item in read_records(path, type(items[0]))] == ["a", "b", "c"]
    assert not [p for p in path.parent.iterdir() if p.name.startswith(".")]


def test_an_invalid_line_is_reported_with_its_line_number(tmp_path: Path) -> None:
    path = tmp_path / "passages.jsonl"
    good = make_passage().model_dump_json()
    path.write_text(good + "\n" + '{"id": "p02"}\n', encoding="utf-8")
    with pytest.raises(DataError, match=r"passages.jsonl:2: "):
        read_records(path, Passage)


def test_a_missing_data_file_is_a_data_error(tmp_path: Path) -> None:
    with pytest.raises(DataError, match="does not exist"):
        read_records(tmp_path / "absent.jsonl", Passage)


CANDIDATES = """
[[candidates]]
provider = "openai"
model = "cheap-model"

[[candidates]]
provider = "google"
model = "dear-model"
"""


def _mapping_file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "mapping.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_shipped_mapping_settings_name_one_candidate_from_each_provider() -> None:
    study = load_settings(REPOSITORY / "config.toml")
    mapping = load_mapping_settings(REPOSITORY / "mapping.toml", study)
    assert {c.provider: c.model for c in mapping.candidates} == {
        "openai": "gpt-6.2-sol",
        "google": "gemini-4-hydrogen",
        "anthropic": "claude-haiku-5-5",
    }
    assert (mapping.sample_per_judge, mapping.reasons_per_mechanism) == (50, 6)
    assert mapping.chosen().model == "claude-haiku-5-5"


@pytest.mark.parametrize("model", ["judge-model", "generator-model"])
def test_a_model_that_judged_or_wrote_answers_cannot_be_a_candidate(
    tmp_path: Path, model: str
) -> None:
    study = load_settings(_write(tmp_path, MINIMAL))
    path = _mapping_file(tmp_path, CANDIDATES.replace("dear-model", model))
    with pytest.raises(ConfigError, match=f"{model} judged or wrote answers"):
        load_mapping_settings(path, study)


def test_the_mapper_must_be_a_candidate_and_must_be_chosen_before_it_is_used(
    tmp_path: Path,
) -> None:
    study = load_settings(_write(tmp_path, MINIMAL))
    unchosen = load_mapping_settings(_mapping_file(tmp_path, CANDIDATES), study)
    with pytest.raises(ConfigError, match="no mapper is chosen"):
        unchosen.chosen()
    chosen = _mapping_file(tmp_path, 'mapper = "dear-model"\n' + CANDIDATES)
    assert load_mapping_settings(chosen, study).chosen().provider == "google"
    stranger = _mapping_file(tmp_path, 'mapper = "other-model"\n' + CANDIDATES)
    with pytest.raises(ConfigError, match="not one of the candidates"):
        load_mapping_settings(stranger, study)
