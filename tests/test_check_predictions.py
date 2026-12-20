"""The registered predictions, applied to invented scores whose outcome is known by hand.

What is tested: which shares the check reads from a score set, the rules at and just below
each line, and what stops it. What is not: the scorer's own figures (`test_scoring_v2.py`).
Nothing is mocked; every score set is built in memory.
"""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from meaning_evals.errors import DataError
from meaning_evals.schema import JudgeArm, Tier
from meaning_evals.scoring import Figure, ScoreSet

from .builders import FIXED_NOW


def _script() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "scripts" / "check_predictions.py"
    spec = importlib.util.spec_from_file_location("check_predictions", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check = _script()
Outcome, Worry = check.Outcome, check.Worry


def _judge(name: str = "a", **percent: float) -> Any:
    """A judge that bears out all four predictions, but for the shares given in per cent."""
    usual = {
        "explicit": 97, "misleading": 80, "explicit_without_list": 95,
        "misleading_without_list": 60, "just_short": 20, "rewordings": 2,
    }  # fmt: skip
    return check.Shares(name, **{k: Fraction(v) / 100 for k, v in (usual | percent).items()})


def _panel(**percent: float) -> list[Any]:
    return [_judge(name, **percent) for name in ("a", "b", "c")]


def _figure(section: str, metric: str, run: int, found: int, n: int, **where: Any) -> Figure:
    return Figure(
        section=section, metric=metric, judge="claude", run=run, value=found / n, low=0.0,
        high=1.0, n=n, interval="exact", **where,
    )  # fmt: skip


def _scores(figures: list[Figure]) -> ScoreSet:
    return ScoreSet(
        scored_at=FIXED_NOW, gold_file="data/gold.jsonl", items=0, gold_labels=0, units=0,
        excluded_gold_labels=0, excluded_judge_results=0, unlabelled_judge_results=0,
        bootstrap_resamples=1, bootstrap_seed=1, judges=(), raters=(), figures=tuple(figures),
        intent_disagreements=(),
    )  # fmt: skip


# Found by tier, arm and run; then flagged by kind and run. Each tier's size is v2's own.
SIZES = {Tier.ASSERTION: 122, Tier.INFERENCE: 84, Tier.STANCE: 66}
FOUND = {
    (Tier.ASSERTION, JudgeArm.CLOSED): (120, 118), (Tier.ASSERTION, JudgeArm.OPEN): (110, 112),
    (Tier.INFERENCE, JudgeArm.CLOSED): (70, 72), (Tier.INFERENCE, JudgeArm.OPEN): (50, 48),
    (Tier.STANCE, JudgeArm.CLOSED): (40, 38), (Tier.STANCE, JudgeArm.OPEN): (20, 22),
}  # fmt: skip
FLAGGED = {"false_alarm_distractor": (96, (12, 14)), "false_alarm_near_miss": (288, (3, 6))}


def _claude_figures() -> list[Figure]:
    by_tier = [
        _figure("tier", "detection_recall", run, counts[run - 1], SIZES[tier], tier=tier, arm=arm)
        for (tier, arm), counts in FOUND.items()
        for run in (1, 2)
    ]
    by_kind = [
        _figure("detection", metric, run, counts[run - 1], n, arm=JudgeArm.CLOSED)
        for metric, (n, counts) in FLAGGED.items()
        for run in (1, 2)
    ]
    # Figures the predictions do not use, which must not be read in place of the ones they do.
    decoys = [
        _figure("detection", "false_alarm_near_miss", 1, 99, 288, arm=JudgeArm.OPEN),
        _figure("tier", "recall", 1, 1, 122, tier=Tier.ASSERTION, arm=JudgeArm.CLOSED),
    ]
    return by_tier + by_kind + decoys


def test_shares_pool_inference_with_stance_and_average_the_two_runs() -> None:
    read = check.shares(_scores(_claude_figures()), "claude")
    assert read == check.Shares(
        judge="claude",
        explicit=Fraction(119, 122),
        misleading=Fraction(110, 150),
        explicit_without_list=Fraction(111, 122),
        misleading_without_list=Fraction(70, 150),
        just_short=Fraction(13, 96),
        rewordings=Fraction(9, 576),
    )


def test_a_missing_run_stops_the_check() -> None:
    figures = [f for f in _claude_figures() if f.run == 1]
    with pytest.raises(DataError, match="0 figures match"):
        check.shares(_scores(figures), "claude")


def test_a_figure_given_twice_stops_the_check() -> None:
    figures = _claude_figures()
    with pytest.raises(DataError, match="2 figures match"):
        check.shares(_scores([*figures, figures[0]]), "claude")


def test_a_figure_without_a_value_stops_the_check() -> None:
    first, *rest = _claude_figures()
    with pytest.raises(DataError, match="no share for claude"):
        check.shares(_scores([first.model_copy(update={"value": None}), *rest]), "claude")


def test_a_panel_as_predicted_bears_out_all_four_and_leaves_the_worry_standing() -> None:
    assert check.assess(_panel()) == check.Assessment(
        explicit=Outcome.HOLDS,
        misleading=Outcome.HOLDS,
        just_short=Outcome.HOLDS,
        no_list=Outcome.HOLDS,
        worry=Worry.STANDS,
    )


def test_one_judge_below_the_explicit_line_makes_the_second_prediction_unreadable() -> None:
    panel = [*_panel()[:2], _judge("c", explicit=89.99)]
    made = check.assess(panel)
    assert (made.explicit, made.misleading) == (Outcome.FAILS, Outcome.UNREADABLE)
    assert made.worry is Worry.UNDECIDED


@pytest.mark.parametrize(
    ("field", "on_the_line", "just_off"),
    [
        ("explicit", {"explicit": 90}, {"explicit": 89.99}),
        ("misleading", {"misleading": 87}, {"misleading": 87.01}),
        ("just_short", {"just_short": 7}, {"just_short": 6.99}),
        ("no_list", {"misleading_without_list": 68}, {"misleading_without_list": 68.01}),
    ],
)
def test_a_share_exactly_on_a_line_meets_it(
    field: str, on_the_line: dict[str, float], just_off: dict[str, float]
) -> None:
    assert getattr(check.assess(_panel(**on_the_line)), field) is Outcome.HOLDS
    assert getattr(check.assess(_panel(**just_off)), field) is Outcome.FAILS


@pytest.mark.parametrize(
    ("field", "misses"),
    [
        ("misleading", {"misleading": 96}),
        ("just_short", {"just_short": 2}),
        ("no_list", {"misleading_without_list": 80}),
    ],
)
def test_two_judges_carry_a_prediction_and_one_does_not(
    field: str, misses: dict[str, float]
) -> None:
    usual, missing = _panel(), _panel(**misses)
    assert getattr(check.assess([*usual[:2], missing[2]]), field) is Outcome.HOLDS
    assert getattr(check.assess([usual[0], *missing[1:]]), field) is Outcome.FAILS


def test_the_worry_is_wrong_when_two_judges_find_the_misleading_without_false_alarms() -> None:
    finds = _panel(misleading=90, rewordings=10)
    assert check.assess(finds).worry is Worry.WRONG
    short = replace(finds[0], misleading=Fraction(8999, 10000))
    assert check.assess([short, *finds[1:]]).worry is Worry.WRONG
    assert check.assess([short, short, finds[2]]).worry is Worry.UNDECIDED


def test_the_worry_is_not_shown_wrong_when_the_first_prediction_fails() -> None:
    finds = _panel(misleading=96)
    assert check.assess(finds).worry is Worry.WRONG
    harder = _judge("c", explicit=85, misleading=85)
    assert check.assess([*finds[:2], harder]).worry is Worry.UNDECIDED


def test_a_judge_that_flags_rewordings_too_does_not_show_the_worry_wrong() -> None:
    assert check.assess(_panel(misleading=96, rewordings=10.01)).worry is Worry.UNDECIDED


def test_the_check_reports_a_missing_score_file_and_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert check.main([str(tmp_path / "absent.json")]) == 1
    assert "absent.json" in capsys.readouterr().err
