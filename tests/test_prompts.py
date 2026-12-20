"""The prompt templates: their placeholders, and what the unprompted arm must never be told."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from meaning_evals.errors import ConfigError
from meaning_evals.prompts import PLACEHOLDERS, load_prompts, mechanism_catalogue, render
from meaning_evals.schema import MECHANISM_TEXT, Tier, mechanisms_in

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"
UNPROMPTED_TEMPLATES = ("unprompted", "unprompted_system")

# Words that would tell a model it is writing for the study rather than for a reader. Any of
# them on the unprompted path destroys the only thing that arm measures.
STUDY_WORDS = re.compile(
    r"diverg|mechanism|evaluat|\btest|judge|label|faithful|research|benchmark|"
    r"rewrit|reword|altered|near.miss|distractor|floor|meaning|study|experiment",
    re.IGNORECASE,
)


def _template_text(name: str) -> str:
    return (PROMPTS_DIR / f"{name}.txt").read_text(encoding="utf-8")


def test_the_shipped_templates_load_with_their_placeholders() -> None:
    prompts = load_prompts(PROMPTS_DIR)
    assert set(PLACEHOLDERS) == set(vars(prompts))


@pytest.mark.parametrize("name", UNPROMPTED_TEMPLATES)
def test_the_unprompted_templates_say_nothing_of_the_study(name: str) -> None:
    text = _template_text(name)
    assert STUDY_WORDS.findall(text) == []
    lowered = text.lower()
    named = [
        word
        for mechanism, entry in MECHANISM_TEXT.items()
        for word in (mechanism.value, entry.label.lower())
        if word in lowered
    ]
    assert named == []


def test_the_study_word_check_catches_the_generator_system_prompt() -> None:
    assert STUDY_WORDS.findall(_template_text("generator_system"))


def test_a_template_with_the_wrong_placeholders_is_refused(tmp_path: Path) -> None:
    for name in PLACEHOLDERS:
        (tmp_path / f"{name}.txt").write_text(_template_text(name), encoding="utf-8")
    (tmp_path / "unprompted.txt").write_text("Answer: $question", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"unprompted\.txt must use exactly"):
        load_prompts(tmp_path)


def test_the_catalogue_groups_the_mechanisms_by_tier_with_their_questions() -> None:
    catalogue = mechanism_catalogue()
    headings = [catalogue.index(f"{tier.value.upper()} — ") for tier in Tier]
    assert headings == sorted(headings)
    for n, tier in enumerate(Tier):
        end = headings[n + 1] if n + 1 < len(headings) else len(catalogue)
        block = catalogue[headings[n] : end]
        for mechanism in mechanisms_in(tier):
            text = MECHANISM_TEXT[mechanism]
            assert f"- {mechanism.value}: {text.definition}" in block
            assert f"Ask: {text.diagnostic}" in block
            assert text.floor in block


def test_the_catalogue_without_diagnostics_keeps_definitions_and_floors() -> None:
    catalogue = mechanism_catalogue(with_diagnostic=False)
    assert "Ask:" not in catalogue
    assert all(text.floor in catalogue for text in MECHANISM_TEXT.values())


def test_only_the_divergent_prompt_takes_a_site() -> None:
    """A site is generation intent; a judge or a twin that saw it would be told the answer."""
    site_placeholders = {"site_line", "site_note"}
    takers = [name for name, used in PLACEHOLDERS.items() if used & site_placeholders]
    assert takers == ["divergent"]
    assert site_placeholders <= PLACEHOLDERS["divergent"]


def test_the_closed_judge_prompt_carries_the_catalogue_and_the_open_one_does_not() -> None:
    prompts = load_prompts(PROMPTS_DIR)
    context = {"passage": "P", "question": "Q", "answer": "A"}
    closed = render(prompts.judge_closed, mechanisms=mechanism_catalogue(), **context)
    opened = render(prompts.judge_open, **context)
    assert mechanism_catalogue() in closed
    assert not [m for m in MECHANISM_TEXT if m.value in opened]
    assert not [t.label for t in MECHANISM_TEXT.values() if t.label.lower() in opened.lower()]


def test_the_revision_prompt_holds_an_answer_to_every_rule_of_the_faithful_prompt() -> None:
    """A revised faithful answer is held to the standard of a first one (ADR 0006)."""
    faithful = _template_text("faithful")
    rules = faithful[faithful.index("The answer must be faithful") : faithful.index("Write two")]
    assert rules.strip()
    assert rules in _template_text("faithful_revision")
