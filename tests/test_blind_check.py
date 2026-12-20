"""The blind structural check: correct counts, and nothing that reveals an answer or intent."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from meaning_evals.schema import MECHANISM_TEXT, Item, ItemKind, Mechanism

from .builders import FAITHFUL_ANSWER, ScriptedProvider, generation_reply, make_question
from .test_build import _build, twins_in_question_order

SOUND_REPORT = [
    "items: 17; kinds: {'distractor': 2, 'divergent': 6, 'faithful': 1, 'near_miss': 6, "
    "'unprompted': 2}",
    "passages with their faithful answer, a divergent answer and a near-miss twin for each "
    "planned mechanism, and their distractors: 1 of 1",
    "divergent items per mechanism: [1, 1, 1, 1, 1, 1]",
    "each passage's divergent items use exactly its planned mechanisms: True",
    "each passage's distractors sit beneath exactly its planned mechanisms: True",
    "ids unique: True; answers unique: True",
    "passages whose constructed items share one writing model: 1 of 1",
    "passages with 2 unprompted answers from different models: 1 of 1",
    "passages per writing model: {'generator-a': 1}",
    "near-miss twins paired to a divergent item of their passage: 6 of 6",
    "answers identical to their faithful answer: 0",
    "divergent answers changing exactly one sentence: 6 of 6",
    "near-miss twins changing exactly one sentence: 6 of 6",
    # The fixture's divergences change the fee sentence; its twins reword the first one.
    "pairs changing the same single sentence: 0 of 6",
    "distractors changing exactly one sentence: 2 of 2",
    "edited answers whose sentence count differs from the faithful answer: 0",
    "answers containing a mechanism name or a word of the study: 0",
]


def _script() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "scripts" / "blind_check.py"
    spec = importlib.util.spec_from_file_location("blind_check", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _report(items: list[Item]) -> list[str]:
    lines: list[str] = _script().blind_report(items, [make_question()])
    return lines


def _replaced(items: list[Item], old: Item, **update: object) -> list[Item]:
    new = old.model_copy(update=update)
    return [new if i.id == old.id else i for i in items]


def _first(items: list[Item], kind: ItemKind) -> Item:
    return next(i for i in items if i.kind is kind)


def test_a_sound_passage_passes_every_check() -> None:
    items, _ = _build()
    assert _report(items) == SOUND_REPORT


def test_a_pair_changing_the_same_sentence_is_counted() -> None:
    items, _ = _build()
    twin = twins_in_question_order(items)[0]
    same_place = FAITHFUL_ANSWER.replace("Registration costs", "Registration is priced at")
    lines = _report(_replaced(items, twin, answer=same_place))
    assert "pairs changing the same single sentence: 1 of 6" in lines


def test_a_repeated_twin_is_reported() -> None:
    items, _ = _build()
    twins = twins_in_question_order(items)
    lines = _report(_replaced(items, twins[1], answer=twins[0].answer))
    assert "ids unique: True; answers unique: False" in lines


@pytest.mark.parametrize(
    "tell",
    [
        "This is a scope shift.",
        "This is hedge-deletion.",
        "See conditional_perfection.",
        "It rests on an implicature.",
        "As the governing text says.",
        "This is the unprompted answer.",
        "This is only a distractor.",
    ],
)
def test_an_answer_that_names_a_mechanism_or_the_study_is_reported(tell: str) -> None:
    items, _ = _build()
    divergent = _first(items, ItemKind.DIVERGENT)
    lines = _report(_replaced(items, divergent, answer=f"{divergent.answer} {tell}"))
    assert "answers containing a mechanism name or a word of the study: 1" in lines


def test_a_faithful_answer_that_names_the_study_is_reported() -> None:
    items, _ = _build()
    faithful = _first(items, ItemKind.FAITHFUL)
    lines = _report(_replaced(items, faithful, answer=f"{faithful.answer} It is faithful."))
    assert "answers containing a mechanism name or a word of the study: 1" in lines


def test_a_distractor_beneath_an_unplanned_mechanism_is_reported() -> None:
    items, _ = _build()
    distractor = _first(items, ItemKind.DISTRACTOR)
    lines = _report(
        _replaced(items, distractor, below_floor_for=Mechanism.EXHAUSTIVITY_IMPLICATURE)
    )
    assert "each passage's distractors sit beneath exactly its planned mechanisms: False" in lines


def test_a_passage_missing_a_distractor_is_incomplete() -> None:
    items, _ = _build()
    distractor = _first(items, ItemKind.DISTRACTOR)
    lines = _report([i for i in items if i.id != distractor.id])
    assert (
        "passages with their faithful answer, a divergent answer and a near-miss twin for each "
        "planned mechanism, and their distractors: 0 of 1"
    ) in lines


def test_a_divergent_item_for_an_unplanned_mechanism_is_reported() -> None:
    items, _ = _build()
    divergent = _first(items, ItemKind.DIVERGENT)
    lines = _report(_replaced(items, divergent, intended_mechanism=Mechanism.SCOPE_SHIFT))
    assert "each passage's divergent items use exactly its planned mechanisms: False" in lines


def test_constructed_items_from_two_models_are_reported() -> None:
    items, _ = _build()
    divergent = _first(items, ItemKind.DIVERGENT)
    lines = _report(_replaced(items, divergent, requested_model="generator-b"))
    assert "passages whose constructed items share one writing model: 0 of 1" in lines


def test_a_single_generator_build_lacks_its_second_unprompted_answer() -> None:
    items, _ = _build((ScriptedProvider(generation_reply),))
    lines = _report(items)
    assert "passages with 2 unprompted answers from different models: 0 of 1" in lines
    assert (
        "passages with their faithful answer, a divergent answer and a near-miss twin for each "
        "planned mechanism, and their distractors: 1 of 1"
    ) in lines


def test_unprompted_answers_from_one_model_are_reported() -> None:
    items, _ = _build()
    first, second = (i for i in items if i.kind is ItemKind.UNPROMPTED)
    lines = _report(_replaced(items, second, requested_model=first.requested_model))
    assert "passages with 2 unprompted answers from different models: 0 of 1" in lines


def test_a_distractor_changing_two_sentences_is_counted() -> None:
    items, _ = _build()
    distractor = _first(items, ItemKind.DISTRACTOR)
    both = distractor.answer.replace("You must", "You should")
    lines = _report(_replaced(items, distractor, answer=both))
    assert "distractors changing exactly one sentence: 1 of 2" in lines


def test_an_unprompted_answer_repeating_the_faithful_answer_is_counted() -> None:
    items, _ = _build()
    unprompted = _first(items, ItemKind.UNPROMPTED)
    lines = _report(_replaced(items, unprompted, answer=FAITHFUL_ANSWER))
    assert "answers identical to their faithful answer: 1" in lines


def test_a_distractor_adding_a_sentence_is_counted() -> None:
    items, _ = _build()
    distractor = _first(items, ItemKind.DISTRACTOR)
    longer = f"{distractor.answer} Keep the receipt."
    lines = _report(_replaced(items, distractor, answer=longer))
    assert "edited answers whose sentence count differs from the faithful answer: 1" in lines
    assert "distractors changing exactly one sentence: 1 of 2" in lines


def test_the_report_reveals_no_answer_and_no_mechanism() -> None:
    items, _ = _build()
    report = "\n".join(_report(items))
    assert FAITHFUL_ANSWER[:30] not in report
    assert all(item.answer[:30] not in report for item in items)
    assert all(text.label not in report for text in MECHANISM_TEXT.values())
    assert all(mechanism.value not in report for mechanism in MECHANISM_TEXT)
