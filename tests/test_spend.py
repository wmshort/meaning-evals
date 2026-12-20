"""The spend projection: what the run has cost, and what all of it would cost at that rate."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from meaning_evals.config import Settings
from meaning_evals.errors import ConfigError
from meaning_evals.schema import (
    DescriptionMapping,
    Item,
    ItemId,
    ItemKind,
    JudgeArm,
    JudgeResult,
)

from .builders import FIXED_NOW, make_item, make_question, make_result

# Invented rates, per million tokens, chosen so the arithmetic is easy to follow.
RATES = {
    "writer-a": (1.0, 10.0),
    "writer-b": (2.0, 20.0),
    "judge-x": (4.0, 40.0),
}


def _script() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "scripts" / "spend.py"
    spec = importlib.util.spec_from_file_location("spend", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # A dataclass looks its module up by name, so the script must be registered first.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _settings(arms: tuple[str, ...] = ("closed",)) -> Settings:
    return Settings.model_validate(
        {
            "generators": [
                {"provider": "google", "model": "writer-a"},
                {"provider": "anthropic", "model": "writer-b"},
            ],
            "judges": [{"name": "x", "provider": "anthropic", "model": "judge-x"}],
            "judging": {"runs": 2, "arms": list(arms)},
            "worksheet": {"seed": 1},
            "scoring": {"seed": 1},
        }
    )


def _written(model: str, kind: ItemKind, n: int, tokens: tuple[int, int] | None) -> list[Item]:
    made = [make_item(f"{model}-{kind.value}-{i}", kind) for i in range(n)]
    update: dict[str, object] = {"requested_model": model}
    if tokens is not None:
        update |= {"input_tokens": tokens[0], "output_tokens": tokens[1]}
    return [item.model_copy(update=update) for item in made]


def _judged(n: int, tokens: tuple[int, int]) -> list[JudgeResult]:
    results = [make_result(f"p01-{i}", "x", 1, False) for i in range(n)]
    update = {"requested_model": "judge-x", "input_tokens": tokens[0], "output_tokens": tokens[1]}
    return [result.model_copy(update=update) for result in results]


def _questions() -> list[object]:
    return [make_question("p01"), make_question("p02")]


def test_the_planned_calls_follow_the_build_and_judging_design() -> None:
    spend = _script()
    generation = spend.planned_generation(_settings(), _questions())
    # p01 is written by writer-a, p02 by writer-b; each writes one unprompted answer for both.
    for model in ("writer-a", "writer-b"):
        assert generation[(model, ItemKind.FAITHFUL)] == 1
        assert generation[(model, ItemKind.DIVERGENT)] == 6
        assert generation[(model, ItemKind.NEAR_MISS)] == 6
        assert generation[(model, ItemKind.DISTRACTOR)] == 2
        assert generation[(model, ItemKind.UNPROMPTED)] == 2
    judging = spend.planned_judging(_settings(("closed", "open")), _questions())
    assert judging == {("judge-x", JudgeArm.CLOSED): 68, ("judge-x", JudgeArm.OPEN): 68}


def test_spend_so_far_is_priced_at_each_models_rate() -> None:
    items = _written("writer-a", ItemKind.FAITHFUL, 2, (1_000_000, 100_000))
    projection = _script().project(_settings(), _questions(), items, [], RATES)
    # Two calls at writer-a's rates: 2 x (1.0 + 1.0) dollars.
    assert projection.spent == pytest.approx(4.0)
    assert projection.calls_without_tokens == 0


def test_a_kind_not_yet_measured_borrows_its_writers_mean_and_says_so() -> None:
    items = _written("writer-a", ItemKind.FAITHFUL, 1, (1_000, 100)) + _written(
        "writer-b", ItemKind.FAITHFUL, 1, (2_000, 200)
    )
    results = _judged(1, (3_000, 300))
    projection = _script().project(_settings(), _questions(), items, results, RATES)
    # Each writer makes 17 calls, priced at its one measured call.
    writer_a = 17 * (1_000 * 1.0 + 100 * 10.0) / 1e6
    writer_b = 17 * (2_000 * 2.0 + 200 * 20.0) / 1e6
    judge = 68 * (3_000 * 4.0 + 300 * 40.0) / 1e6
    assert projection.total == pytest.approx(writer_a + writer_b + judge)
    assert ("writer-a", "divergent") in projection.borrowed
    assert projection.unmeasured == []


def test_a_judge_arm_never_measured_leaves_the_projection_incomplete() -> None:
    items = _written("writer-a", ItemKind.FAITHFUL, 1, (1_000, 100))
    projection = _script().project(_settings(), _questions(), items, [], RATES)
    assert ("judge-x", "closed") in projection.unmeasured
    assert ("writer-b", "faithful") in projection.unmeasured


def test_the_anthropic_share_is_reported_apart() -> None:
    items = _written("writer-a", ItemKind.FAITHFUL, 1, (1_000, 100)) + _written(
        "writer-b", ItemKind.FAITHFUL, 1, (2_000, 200)
    )
    results = _judged(1, (3_000, 300))
    projection = _script().project(_settings(), _questions(), items, results, RATES)
    anthropic = 17 * (2_000 * 2.0 + 200 * 20.0) / 1e6 + 68 * (3_000 * 4.0 + 300 * 40.0) / 1e6
    assert projection.by_provider["anthropic"] == pytest.approx(anthropic)


@pytest.mark.parametrize(
    ("ceiling", "cap", "status"),
    [(1_000.0, 1_000.0, 0), (0.5, 1_000.0, 1), (1_000.0, 0.5, 1)],
    ids=["under", "over-ceiling", "over-anthropic-cap"],
)
def test_the_verdict_stops_a_run_projected_past_either_limit(
    ceiling: float, cap: float, status: int
) -> None:
    items = _written("writer-a", ItemKind.FAITHFUL, 1, (1_000, 100)) + _written(
        "writer-b", ItemKind.FAITHFUL, 1, (2_000, 200)
    )
    spend = _script()
    projection = spend.project(_settings(), _questions(), items, _judged(1, (3_000, 300)), RATES)
    lines, verdict = spend.verdict(projection, ceiling=ceiling, anthropic_cap=cap)
    assert verdict == status
    assert lines


def test_an_incomplete_projection_is_not_a_pass() -> None:
    spend = _script()
    items = _written("writer-a", ItemKind.FAITHFUL, 1, (1_000, 100))
    projection = spend.project(_settings(), _questions(), items, [], RATES)
    _, verdict = spend.verdict(projection, ceiling=1_000.0, anthropic_cap=1_000.0)
    assert verdict == 2


def test_calls_without_token_counts_are_counted_not_priced() -> None:
    items = _written("writer-a", ItemKind.FAITHFUL, 2, None)
    projection = _script().project(_settings(), _questions(), items, [], RATES)
    assert projection.calls_without_tokens == 2
    assert projection.spent == 0.0


def _two_writers() -> list[Item]:
    return _written("writer-a", ItemKind.FAITHFUL, 1, (1_000, 100)) + _written(
        "writer-b", ItemKind.FAITHFUL, 1, (2_000, 200)
    )


def test_replaced_items_count_as_spent_and_in_the_projected_total() -> None:
    spend, items, results = _script(), _two_writers(), _judged(1, (3_000, 300))
    first = _written("writer-b", ItemKind.FAITHFUL, 1, (1_000_000, 100_000))[0]
    replaced = [first.model_copy(update={"answer": "An earlier answer."})]
    before = spend.project(_settings(), _questions(), items, results, RATES)
    after = spend.project(_settings(), _questions(), items, results, RATES, replaced=replaced)
    # One call at writer-b's rates: 2.0 + 2.0 dollars, all of it Anthropic's.
    assert after.replaced == pytest.approx(4.0)
    assert after.spent - before.spent == pytest.approx(4.0)
    assert after.total - before.total == pytest.approx(4.0)
    assert after.by_provider["anthropic"] - before.by_provider["anthropic"] == pytest.approx(4.0)
    lines, _ = spend.verdict(after, ceiling=1_000.0, anthropic_cap=1_000.0)
    assert any("replaced $4.00" in line for line in lines)


def test_a_replaced_record_identical_to_a_stored_item_is_counted_once() -> None:
    spend, items = _script(), _two_writers()
    before = spend.project(_settings(), _questions(), items, [], RATES)
    after = spend.project(_settings(), _questions(), items, [], RATES, replaced=[items[1]] * 2)
    assert after.spent == pytest.approx(before.spent)
    assert after.replaced == 0.0


def _mapped(model: str, tokens: tuple[int, int] | None, n: int = 1) -> list[DescriptionMapping]:
    return [
        DescriptionMapping(
            rater=model,
            item_id=ItemId(f"p01-{i}"),
            judge="x",
            run=1,
            choice="none",
            mapped_at=FIXED_NOW,
            returned_model_id=model,
            raw="{}",
            input_tokens=tokens[0] if tokens else None,
            output_tokens=tokens[1] if tokens else None,
        )
        for i in range(n)
    ]


def _with_mapping(mappings: list[DescriptionMapping]) -> tuple[ModuleType, Any, Any]:
    """The projection before and after the mapping is counted, at 2.0 in and 20.0 out."""
    spend = _script()
    before, after = (
        spend.project(_settings(), _questions(), _two_writers(), _judged(1, (3_000, 300)), RATES)
        for _ in range(2)
    )
    spend.count_mapping(mappings, {"mapper": "anthropic"}, after, {"mapper": (2.0, 20.0)})
    return spend, before, after


def test_the_mapping_counts_as_spent_in_the_total_and_against_its_provider() -> None:
    spend, before, after = _with_mapping(_mapped("mapper", (1_000_000, 100_000), n=2))
    assert after.mapping == pytest.approx(8.0)
    for name in ("spent", "total"):
        assert getattr(after, name) - getattr(before, name) == pytest.approx(8.0)
    assert after.by_provider["anthropic"] - before.by_provider["anthropic"] == pytest.approx(8.0)
    lines, status = spend.verdict(after, ceiling=1_000.0, anthropic_cap=1_000.0)
    assert any("mapping $8.00" in line for line in lines)
    assert status == 0


def test_the_mapping_has_a_limit_of_its_own() -> None:
    spend, _, after = _with_mapping(_mapped("mapper", (1_000_000, 100_000), n=6))
    lines, status = spend.verdict(after, ceiling=1_000.0, anthropic_cap=1_000.0)
    assert (lines[-1], status) == ("OVER: the mapping and its trial have a limit of $20.00", 1)


def test_the_experts_own_mappings_cost_nothing_and_a_call_without_tokens_is_counted() -> None:
    his = _mapped("a1", None)[0].model_copy(update={"returned_model_id": None, "raw": None})
    _, before, after = _with_mapping([his, *_mapped("mapper", None)])
    assert (after.mapping, after.spent) == (0.0, before.spent)
    assert after.calls_without_tokens == before.calls_without_tokens + 1


def test_a_mapping_by_a_model_that_is_no_candidate_is_refused() -> None:
    with pytest.raises(ConfigError, match="mapped by stranger, not a candidate"):
        _with_mapping(_mapped("stranger", (1, 1)))


def test_a_model_without_a_rate_is_refused() -> None:
    items = _written("writer-a", ItemKind.FAITHFUL, 1, (1_000, 100))
    with pytest.raises(ConfigError, match="judge-x, writer-b"):
        _script().project(_settings(), _questions(), items, [], {"writer-a": (1.0, 1.0)})
