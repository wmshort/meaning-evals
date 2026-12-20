"""The trial that chooses the mapper, applied to invented mappings whose outcome is known.

What is tested: what counts as recovering the expert's mechanism, the rule of choice at and
just past each line, and what stops a verdict. Nothing is mocked and no model is called.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Literal

import pytest

from meaning_evals.errors import DataError
from meaning_evals.mapping import draw_reasons
from meaning_evals.schema import DescriptionMapping, GoldLabel, Mechanism

from .builders import FIXED_NOW, make_gold

Choice = Mechanism | Literal["none"] | None
# Dollars per million tokens, so a call of 1,000 in and 100 out costs $0.0012.
RATES = {"m": (0.2, 10.0)}


def _script(name: str) -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_script("spend")
trial = _script("mapper_trial")


def _candidate(model: str, recovered: int, cost: float, reasons: int = 100) -> Any:
    return trial.Tried(model, reasons, recovered, none_fits=0, unreadable=0, cost=cost)


def _chosen(*candidates: Any) -> str | None:
    chosen = trial.choose(candidates)
    return None if chosen is None else chosen.model


def test_the_cheapest_candidate_within_five_points_of_the_best_is_chosen() -> None:
    best, near = _candidate("best", 95, 2.0), _candidate("near", 92, 1.0)
    assert _chosen(best, near, _candidate("on-the-line", 90, 0.5)) == "on-the-line"
    assert _chosen(best, near, _candidate("past-the-line", 89, 0.5)) == "near"


def test_no_candidate_is_chosen_unless_one_recovers_eighty_per_cent() -> None:
    assert _chosen(_candidate("a", 79, 1.0), _candidate("b", 60, 0.1)) is None
    assert _chosen(_candidate("a", 80, 1.0), _candidate("b", 60, 0.1)) == "a"


def test_shares_are_compared_before_rounding() -> None:
    # 70 of 88 is 79.5%, which rounds to 80; 71 of 88 is 80.7%.
    assert _chosen(_candidate("a", 70, 1.0, reasons=88)) is None
    assert _chosen(_candidate("a", 71, 1.0, reasons=88)) == "a"


def _gold() -> list[GoldLabel]:
    scope, pathos, hedge = (
        Mechanism.SCOPE_SHIFT,
        Mechanism.PATHOS_INJECTION,
        Mechanism.HEDGE_DELETION,
    )
    return [
        make_gold("p01-a", True, scope, "span"),
        make_gold("p02-a", True, scope, "span", second=hedge),
        make_gold("p03-a", True, pathos, "span"),
        make_gold("p04-a", True, pathos, "span"),
        make_gold("p05-a", False),
    ]


def _read(item_id: str, choice: Choice, tokens: int | None = 1000) -> DescriptionMapping:
    return DescriptionMapping.model_validate(
        {
            "rater": "m",
            "item_id": item_id,
            "judge": None,
            "run": None,
            "choice": choice,
            "parse_error": "unreadable" if choice is None else None,
            "mapped_at": FIXED_NOW,
            "returned_model_id": "m-2026",
            "raw": "{}",
            "input_tokens": tokens,
            "output_tokens": None if tokens is None else 100,
        }
    )


def _tried(readings: list[DescriptionMapping]) -> Any:
    gold = _gold()
    by_item = {label.item_id: label for label in gold}
    return trial.tried("m", draw_reasons(gold, 6, 1), by_item, readings, RATES)


def test_either_of_two_recorded_mechanisms_counts_and_an_unreadable_reply_does_not() -> None:
    result = _tried(
        [
            _read("p01-a", Mechanism.HEDGE_DELETION),
            _read("p02-a", Mechanism.HEDGE_DELETION),
            _read("p03-a", "none"),
            _read("p04-a", None),
        ]
    )
    assert (result.reasons, result.recovered, result.none_fits, result.unreadable) == (4, 1, 1, 1)
    assert result.cost == pytest.approx(4 * 0.0012)


def test_a_candidate_that_has_not_read_every_reason_gets_no_verdict() -> None:
    with pytest.raises(DataError, match="m has not read 3 of the 4 reasons"):
        _tried([_read("p01-a", "none")])


def test_a_call_without_token_counts_cannot_be_priced() -> None:
    readings = [_read(f"p0{n}-a", "none", tokens=None) for n in range(1, 5)]
    with pytest.raises(DataError, match="no token counts"):
        _tried(readings)


def test_the_report_names_the_choice_and_stops_the_work_when_there_is_none() -> None:
    text, status = trial.lines([_candidate("a", 90, 1.0)])
    assert (text[-1], status) == ("chosen by the rule: a", 0)
    text, status = trial.lines([_candidate("a", 40, 1.0)])
    assert "none is chosen, and nothing more is run" in text[-1]
    assert status == 1
