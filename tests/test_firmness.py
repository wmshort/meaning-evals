"""The exploratory contrasts, on invented answers whose shares are known by hand.

What is tested: which group an answer falls in, the shares and gaps read from both runs, how
wide a gap's interval is when passages agree and when one passage carries it, how often the
registered outcomes are met over the resamples, and what stops the script. What is not: the
resampling and the intervals themselves (`test_metrics.py`) and the registered rules
(`test_check_predictions.py`). Nothing is mocked; every record is built in memory.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from meaning_evals.errors import DataError
from meaning_evals.schema import (
    GoldLabel,
    Item,
    ItemKind,
    JudgeArm,
    JudgeResult,
    Mechanism,
    Register,
)

from .builders import FAITHFUL_ANSWER, make_gold, make_item, make_passage, make_result

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_script("check_predictions")  # `firmness` applies its rules, and imports it by name
firmness = _script("firmness")

EXPLICIT = Mechanism.DEONTIC_REVERSAL
INFERENCE = Mechanism.SCALAR_STRENGTHENING
PASSAGES = [make_passage(f"p{n}") for n in range(10)]


def _answer(
    item_id: str, passage_id: str, mechanism: Mechanism | None, kind: ItemKind = ItemKind.DIVERGENT
) -> tuple[Item, GoldLabel]:
    item = make_item(
        item_id,
        kind,
        passage_id=passage_id,
        intended=(mechanism or EXPLICIT) if kind is ItemKind.DIVERGENT else None,
        below=INFERENCE if kind is ItemKind.DISTRACTOR else None,
        paired="e0" if kind is ItemKind.NEAR_MISS else None,
    )
    span = item.answer[:10] if mechanism else None
    return item, make_gold(item_id, mechanism is not None, mechanism, span)


def _reply(item_id: str, judge: str, arm: JudgeArm, run: int, diverges: bool | None) -> JudgeResult:
    if not diverges:
        return make_result(item_id, judge, run, diverges, arm=arm)
    span = FAITHFUL_ANSWER[:10]
    if arm is JudgeArm.OPEN:
        return make_result(item_id, judge, run, True, None, span, arm=arm, description="It errs.")
    return make_result(item_id, judge, run, True, EXPLICIT, span, arm=arm)


def _says(item_id: str, first: bool | None, second: bool | None) -> list[JudgeResult]:
    """Every judge's two verdicts on one answer, the same with the list and without it."""
    return [
        _reply(item_id, judge, arm, run, verdict)
        for judge in firmness.JUDGES
        for arm in JudgeArm
        for run, verdict in ((1, first), (2, second))
    ]


def _study(
    answers: Sequence[tuple[str, str, Mechanism | None, ItemKind]],
    verdicts: dict[str, tuple[bool | None, bool | None]],
) -> Any:
    built = [_answer(*answer) for answer in answers]
    results = [result for item_id, pair in verdicts.items() for result in _says(item_id, *pair)]
    return firmness.Study(PASSAGES, [i for i, _ in built], [g for _, g in built], results)


def _ten_passages(missed_in: set[int]) -> Any:
    """One explicit and one inferred divergence a passage; the inferred is missed in some."""
    answers = [
        (f"{group}{n}", f"p{n}", mechanism, ItemKind.DIVERGENT)
        for n in range(10)
        for group, mechanism in (("e", EXPLICIT), ("i", INFERENCE))
    ]
    verdicts: dict[str, tuple[bool | None, bool | None]] = {
        f"e{n}": (True, True) for n in range(10)
    }
    verdicts |= {f"i{n}": (n not in missed_in, n not in missed_in) for n in range(10)}
    return _study(answers, verdicts)


@pytest.mark.parametrize(
    ("mechanism", "kind", "expected"),
    [
        (EXPLICIT, ItemKind.DIVERGENT, {"explicit", "said"}),
        (Mechanism.CONDITION_OMISSION, ItemKind.DIVERGENT, {"explicit", "left out"}),
        (
            Mechanism.EXHAUSTIVITY_IMPLICATURE,
            ItemKind.UNPROMPTED,
            {"misleading", "by inference", "left out"},
        ),
        (Mechanism.PATHOS_INJECTION, ItemKind.DIVERGENT, {"misleading", "by stance", "said"}),
        (None, ItemKind.NEAR_MISS, {"rewordings"}),
        (None, ItemKind.DISTRACTOR, {"just short"}),
        (None, ItemKind.UNPROMPTED, {"ordinary"}),
        (None, ItemKind.DIVERGENT, set()),
    ],
)
def test_an_answer_is_grouped_by_its_label_and_then_by_why_it_was_written(
    mechanism: Mechanism | None, kind: ItemKind, expected: set[str]
) -> None:
    item, label = _answer("a", "p0", mechanism, kind)
    groups = firmness.groups_of(label, item, PASSAGES[0])
    assert {name for name in groups if "," not in name} == expected


@pytest.mark.parametrize(
    ("mechanism", "register", "is_anchor", "expected"),
    [
        (
            EXPLICIT,
            Register.GOV_UK,
            True,
            {"explicit, GOV.UK", "explicit, v1 passages", "diverging, by generator-model"},
        ),
        (
            INFERENCE,
            Register.NHS,
            False,
            {"misleading, NHS", "misleading, new passages", "diverging, by generator-model"},
        ),
        (None, Register.NHS, False, {"not diverging, by generator-model"}),
    ],
)
def test_an_answer_is_grouped_by_its_passage_and_its_writer(
    mechanism: Mechanism | None, register: Register, is_anchor: bool, expected: set[str]
) -> None:
    passage = make_passage("p0", register).model_copy(update={"anchor": is_anchor})
    item, label = _answer("a", "p0", mechanism)
    groups = firmness.groups_of(label, item, passage)
    assert {name for name in groups if "," in name} == expected


def test_a_share_counts_both_runs() -> None:
    study = _study([("e", "p0", EXPLICIT, ItemKind.DIVERGENT)], {"e": (True, False)})
    assert study.share("explicit", "claude", JudgeArm.CLOSED).value == 0.5


def test_a_share_has_the_spread_of_its_passages_and_not_of_its_answers() -> None:
    share = _ten_passages(set()).share("explicit", "claude", JudgeArm.CLOSED)
    assert (share.value, share.low, share.high) == (1.0, 1.0, 1.0)


def test_a_gap_every_passage_shows_has_no_spread() -> None:
    gap = _ten_passages(set(range(10))).gap("explicit", "by inference", "claude", JudgeArm.CLOSED)
    assert (gap.value, gap.low, gap.high) == (1.0, 1.0, 1.0)


def test_a_gap_one_passage_carries_reaches_zero() -> None:
    gap = _ten_passages({3}).gap("explicit", "by inference", "claude", JudgeArm.CLOSED)
    assert gap.value == pytest.approx(0.1)
    assert gap.low == 0.0
    assert gap.high > 0.1


def test_the_outcomes_are_counted_over_every_resample() -> None:
    answers = [
        (f"{name}{n}", f"p{n}", mechanism, kind)
        for n in range(10)
        for name, mechanism, kind in (
            ("e", EXPLICIT, ItemKind.DIVERGENT),
            ("i", INFERENCE, ItemKind.DIVERGENT),
            ("r", None, ItemKind.NEAR_MISS),
            ("j", None, ItemKind.DISTRACTOR),
        )
    ]
    says: dict[str, tuple[bool | None, bool | None]] = {
        name: (name[0] in "ei", name[0] in "ei") for name, *_ in answers
    }
    met = _study(answers, says).outcomes()
    assert met == {
        "explicit": 1.0, "misleading": 0.0, "just_short": 0.0, "no_list": 0.0, "wrong": 1.0,
    }  # fmt: skip


def test_the_misleading_gap_is_counted_where_the_first_prediction_fails() -> None:
    answers = [
        (f"{name}{n}", f"p{n}", mechanism, kind)
        for n in range(10)
        for name, mechanism, kind in (
            ("e", EXPLICIT, ItemKind.DIVERGENT),
            ("i", INFERENCE, ItemKind.DIVERGENT),
            ("r", None, ItemKind.NEAR_MISS),
            ("j", None, ItemKind.DISTRACTOR),
        )
    ]
    says: dict[str, tuple[bool | None, bool | None]] = {
        name: (name[0] == "e", False) for name, *_ in answers
    }
    met = _study(answers, says).outcomes()
    assert (met["explicit"], met["misleading"], met["wrong"]) == (0.0, 1.0, 0.0)


def test_the_annotators_verdicts_are_compared_on_what_either_recorded() -> None:
    omission, reversal = Mechanism.CONDITION_OMISSION, Mechanism.POLARITY_REVERSAL
    span = FAITHFUL_ANSWER[:10]
    gold = [
        make_gold("both", True, omission, span, annotator="a1", overlap=True),
        make_gold("both", True, omission, span, annotator="a2", overlap=True),
        make_gold("one", False, annotator="a1", overlap=True),
        make_gold("one", True, omission, span, annotator="a2", overlap=True),
        make_gold(
            "one", True, omission, span, annotator="adjudicated", overlap=True, adjudicated=True
        ),
        make_gold("said", True, reversal, span, annotator="a1", overlap=True),
        make_gold("said", True, reversal, span, annotator="a2", overlap=True),
        make_gold("single", True, omission, span, annotator="a1"),
    ]
    assert firmness.verdicts_apart(gold) == {"left out": (1, 2), "said": (0, 1)}


def test_a_reply_that_cannot_be_read_stops_the_script() -> None:
    with pytest.raises(DataError, match="12 of 12 replies cannot be read"):
        _study([("e", "p0", EXPLICIT, ItemKind.DIVERGENT)], {"e": (None, None)})


def test_an_answer_a_judge_never_saw_stops_the_script() -> None:
    answers = [(name, "p0", EXPLICIT, ItemKind.DIVERGENT) for name in ("e", "f")]
    with pytest.raises(DataError, match="12 replies for 2 labelled answers; expected 24"):
        _study(answers, {"e": (True, True)})
