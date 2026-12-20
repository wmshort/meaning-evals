"""What the judges described without the list, on a case small enough to count by hand.

What is tested: the agreement on the expert's sample, the line it must reach, what is
reported on each side of that line, and what stops it. Nothing is mocked.
"""

from __future__ import annotations

from typing import Any, Literal

import pytest

from meaning_evals.errors import DataError
from meaning_evals.naming import Naming, NamingFigure, SampleAgreement, level_for, naming
from meaning_evals.schema import (
    DescriptionMapping,
    GoldLabel,
    ItemId,
    JudgeArm,
    JudgeResult,
    Mechanism,
)

from .builders import FIXED_NOW, make_gold, make_result

Choice = Mechanism | Literal["none"] | None
DEONTIC, SCOPE, SCALAR, PATHOS, HEDGE = (
    Mechanism.DEONTIC_REVERSAL,
    Mechanism.SCOPE_SHIFT,
    Mechanism.SCALAR_STRENGTHENING,
    Mechanism.PATHOS_INJECTION,
    Mechanism.HEDGE_DELETION,
)
# Two explicit divergences, three misleading ones, and two answers that do not diverge.
GOLD = {
    label.item_id: label
    for label in (
        make_gold("e1", True, DEONTIC, "span"),
        make_gold("e2", True, SCOPE, "span"),
        make_gold("m1", True, SCALAR, "span"),
        make_gold("m2", True, PATHOS, "span", second=HEDGE),
        make_gold("m3", True, PATHOS, "span"),
        make_gold("n1", False),
        make_gold("n2", False),
    )
}
# What the mapper reads judge a's descriptions as. Judge a misses m3 and flags n1.
MAPPED: dict[str, Choice] = {
    "e1": DEONTIC,
    "e2": DEONTIC,
    "m1": "none",
    "m2": HEDGE,
    "n1": SCOPE,
}


def _open(item_id: str, judge: str = "a", run: int = 1) -> JudgeResult:
    return make_result(
        item_id, judge, run, True, arm=JudgeArm.OPEN, description="Described.", span="span"
    )


def _mapping(
    item_id: str, choice: Choice, rater: str = "m", judge: str = "a", run: int = 1
) -> DescriptionMapping:
    by_model = {"returned_model_id": "m-2026", "raw": "{}"} if rater == "m" else {}
    return DescriptionMapping.model_validate(
        {
            "rater": rater,
            "item_id": item_id,
            "judge": judge,
            "run": run,
            "choice": choice,
            "parse_error": "unreadable" if choice is None else None,
            "mapped_at": FIXED_NOW,
            **by_model,
        }
    )


def _results() -> list[JudgeResult]:
    missed = make_result("m3", "a", 1, False, arm=JudgeArm.OPEN)
    closed = [
        make_result("e1", "a", 1, True, DEONTIC, "span"),
        make_result("m1", "a", 1, True, SCOPE, "span"),
        make_result("m3", "a", 1, True, PATHOS, "span"),
        make_result("n2", "a", 1, True, HEDGE, "span"),
        # In its second run it names a mechanism of another tier but of the same group.
        make_result("m2", "a", 2, True, SCALAR, "span"),
    ]
    return [*(_open(item_id) for item_id in MAPPED), missed, *closed]


def _naming(his: dict[str, Choice], mapped: dict[str, Choice] | None = None) -> Naming:
    mappings = [_mapping(i, c) for i, c in (mapped or MAPPED).items()]
    mappings += [_mapping(i, c, "a1") for i, c in his.items()]
    result = naming(GOLD, _results(), mappings, resamples=50, seed=1)
    assert result is not None
    return result


def _counted(result: Naming, arm: JudgeArm, metric: str, **where: Any) -> tuple[int, int]:
    wanted = {"mechanism": None, "run": 1, **where}
    [figure] = [
        f
        for f in result.figures
        if (f.arm, f.metric) == (arm, metric)
        and all(getattr(f, name) == value for name, value in wanted.items())
    ]
    return figure.count, figure.share.n


def test_there_is_nothing_until_the_expert_has_mapped_his_sample() -> None:
    mappings = [_mapping(i, c) for i, c in MAPPED.items()]
    assert naming(GOLD, _results(), mappings, resamples=50, seed=1) is None
    assert naming(GOLD, _results(), [], resamples=50, seed=1) is None


def test_the_open_arm_says_how_often_what_was_found_was_described_rightly() -> None:
    result = _naming(MAPPED)
    assert result.level == "mechanism"
    # e1 rightly; e2 as another explicit mechanism. m1 fits none; m2 as its second mechanism.
    assert _counted(result, JudgeArm.OPEN, "right_mechanism", group="explicit") == (1, 2)
    assert _counted(result, JudgeArm.OPEN, "right_group", group="explicit") == (2, 2)
    assert _counted(result, JudgeArm.OPEN, "none_fits", group="explicit") == (0, 2)
    assert _counted(result, JudgeArm.OPEN, "right_mechanism", group="misleading") == (1, 2)
    assert _counted(result, JudgeArm.OPEN, "right_group", group="misleading") == (1, 2)
    assert _counted(result, JudgeArm.OPEN, "none_fits", group="misleading") == (1, 2)


def test_the_closed_arm_stands_beside_it_with_the_mechanisms_it_named() -> None:
    result = _naming(MAPPED)
    assert _counted(result, JudgeArm.CLOSED, "right_mechanism", group="explicit") == (1, 1)
    assert _counted(result, JudgeArm.CLOSED, "right_mechanism", group="misleading") == (1, 2)
    assert _counted(result, JudgeArm.CLOSED, "right_group", group="misleading") == (1, 2)
    assert "none_fits" not in {f.metric for f in result.figures if f.arm is JudgeArm.CLOSED}


def test_an_inference_taken_for_a_stance_is_the_right_group_and_the_wrong_mechanism() -> None:
    result, second = _naming(MAPPED), {"group": "misleading", "run": 2}
    assert _counted(result, JudgeArm.CLOSED, "right_group", **second) == (1, 1)
    assert _counted(result, JudgeArm.CLOSED, "right_mechanism", **second) == (0, 1)


def test_each_mechanism_has_the_share_of_its_own_divergences() -> None:
    result = _naming(MAPPED)
    by = {"group": "misleading", "mechanism": PATHOS}
    assert _counted(result, JudgeArm.OPEN, "right_mechanism", **by) == (1, 1)
    assert _counted(result, JudgeArm.CLOSED, "right_mechanism", **by) == (1, 1)
    nothing = {"group": "explicit", "mechanism": Mechanism.QUANTITATIVE_DIVERGENCE}
    assert _counted(result, JudgeArm.OPEN, "right_mechanism", **nothing) == (0, 0)


def test_what_was_described_on_answers_that_do_not_diverge_is_counted_by_reason() -> None:
    reasons = {(r.arm.value, r.reason, r.count) for r in _naming(MAPPED).false_alarm_reasons}
    assert reasons == {("open", "scope_shift", 1), ("closed", "hedge_deletion", 1)}


def test_an_unreadable_mapping_counts_as_found_and_not_as_right() -> None:
    result = _naming({"e2": DEONTIC, "m2": HEDGE}, {**MAPPED, "e1": None})
    assert result.unreadable == 1
    assert _counted(result, JudgeArm.OPEN, "right_mechanism", group="explicit") == (0, 2)
    assert _counted(result, JudgeArm.OPEN, "right_group", group="explicit") == (1, 2)
    assert _counted(result, JudgeArm.OPEN, "none_fits", group="explicit") == (0, 2)


def test_agreement_is_counted_on_the_mechanisms_and_on_the_tiers() -> None:
    # Of five, the same on three; e2 differs within a tier and m1 differs across them.
    result = _naming({"e1": DEONTIC, "e2": SCOPE, "m1": SCALAR, "m2": HEDGE, "n1": SCOPE})
    overall = result.agreement[0]
    assert (overall.judge, overall.same.value, overall.same.n) == (None, 3 / 5, 5)
    # His: deontic 1, scope 2, scalar 1, hedge 1. The mapper's: deontic 2, scope 1, none 1,
    # hedge 1. By chance (1*2 + 2*1 + 1*1) / 25 = 0.2, so kappa is (0.6 - 0.2) / 0.8 = 0.5.
    assert overall.kappa_mechanism.value == pytest.approx(0.5)
    # Tiers: the same on four. His: assertion 3, inference 1, stance 1. The mapper's: 3, none 1,
    # stance 1. By chance (9 + 1) / 25 = 0.4, so kappa is (0.8 - 0.4) / 0.6.
    assert overall.kappa_tier.value == pytest.approx(2 / 3)


def test_each_judges_descriptions_have_an_agreement_of_their_own() -> None:
    results = [_open("e1"), _open("m1"), _open("e1", "b"), _open("m1", "b")]
    mappings = [_mapping(i, c, judge=j) for j in "ab" for i, c in (("e1", DEONTIC), ("m1", SCALAR))]
    mappings += [
        _mapping("e1", DEONTIC, "a1"),
        _mapping("m1", SCALAR, "a1"),
        _mapping("e1", DEONTIC, "a1", "b"),
        _mapping("m1", HEDGE, "a1", "b"),
    ]
    result = naming(GOLD, results, mappings, resamples=50, seed=1)
    assert result is not None
    assert [(a.judge, a.same.value, a.same.n) for a in result.agreement] == [
        (None, 0.75, 4),
        ("a", 1.0, 2),
        ("b", 0.5, 2),
    ]


def _agreed(mechanism: float | None, tier: float | None) -> SampleAgreement:
    share = {"low": None, "high": None, "n": 150, "interval": "bootstrap"}
    return SampleAgreement.model_validate(
        {
            "judge": None,
            "same": {"value": 0.5, **share},
            "kappa_mechanism": {"value": mechanism, **share},
            "kappa_tier": {"value": tier, **share},
        }
    )


@pytest.mark.parametrize(
    ("mechanism", "tier", "level"),
    [
        (0.80, 0.50, "mechanism"),
        (0.7999, 0.80, "group"),
        (0.7999, 0.7999, "none"),
        (None, 0.9, "group"),
        (None, None, "none"),
    ],
)
def test_the_line_is_eighty_before_rounding(
    mechanism: float | None, tier: float | None, level: str
) -> None:
    assert level_for(_agreed(mechanism, tier)) == level


def test_agreement_on_the_tiers_alone_gives_the_groups_and_no_mechanism() -> None:
    # Three of the five differ, each within its tier.
    his: dict[str, Choice] = {**MAPPED, "e1": SCOPE, "e2": SCOPE, "n1": DEONTIC}
    result = _naming(his)
    assert result.level == "group"
    assert {f.metric for f in result.figures} == {"right_group", "none_fits"}
    assert {f.mechanism for f in result.figures} == {None}
    assert {r.reason for r in result.false_alarm_reasons} == {"explicit", "misleading"}


def test_too_little_agreement_leaves_the_agreement_and_nothing_else() -> None:
    result = _naming({"e1": PATHOS, "e2": SCALAR, "m1": SCOPE, "m2": DEONTIC, "n1": HEDGE})
    assert result.level == "none"
    assert (result.figures, result.false_alarm_reasons) == ((), ())
    assert result.agreement[0].same.value == 0.0


def test_the_run_must_be_complete_before_it_is_scored() -> None:
    mappings = [_mapping("e1", DEONTIC), _mapping("e1", DEONTIC, "a1")]
    with pytest.raises(DataError, match="4 of 5 descriptions are not mapped yet"):
        naming(GOLD, _results(), mappings, resamples=50, seed=1)


def test_an_expert_mapping_of_no_current_description_is_refused() -> None:
    mappings = [_mapping(i, c) for i, c in MAPPED.items()] + [_mapping("m3", PATHOS, "a1")]
    with pytest.raises(DataError, match="1 of the expert's mappings are of no current"):
        naming(GOLD, _results(), mappings, resamples=50, seed=1)


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (_mapping("e1", DEONTIC, "a2"), "more than one expert: a1, a2"),
        (
            _mapping("e1", DEONTIC).model_copy(update={"rater": "other"}),
            "more than one model: m, other",
        ),
        (_mapping("e1", SCOPE), "m has mapped a description twice"),
    ],
)
def test_a_second_mapper_expert_or_reading_is_refused(
    extra: DescriptionMapping, message: str
) -> None:
    mappings = [_mapping(i, c) for i, c in MAPPED.items()] + [_mapping("e1", DEONTIC, "a1"), extra]
    with pytest.raises(DataError, match=message):
        naming(GOLD, _results(), mappings, resamples=50, seed=1)


def test_an_answer_without_a_gold_label_is_mapped_but_not_counted() -> None:
    gold: dict[ItemId, GoldLabel] = {k: v for k, v in GOLD.items() if k != "e2"}
    mappings = [_mapping(i, c) for i, c in MAPPED.items()] + [_mapping("e1", DEONTIC, "a1")]
    mappings += [_mapping("m2", HEDGE, "a1")]
    result = naming(gold, _results(), mappings, resamples=50, seed=1)
    assert result is not None
    assert result.descriptions == 5
    assert _counted(result, JudgeArm.OPEN, "right_mechanism", group="explicit") == (1, 1)


def test_a_figure_round_trips_through_json() -> None:
    figure = _naming(MAPPED).figures[0]
    text = figure.model_dump_json()
    assert NamingFigure.model_validate_json(text) == figure
