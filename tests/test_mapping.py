"""Mapping the open arm's descriptions: what the mapper sees, what is kept, what is drawn."""

from __future__ import annotations

import json
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest

from meaning_evals.config import ModelSettings
from meaning_evals.errors import DataError, ProviderError
from meaning_evals.mapping import (
    MAPPING_SCHEMA,
    NOTHING_QUOTED,
    Description,
    Mapper,
    descriptions,
    draw_reasons,
    draw_sample,
    map_description,
    run_mapping,
)
from meaning_evals.prompts import load_prompts, mechanism_catalogue
from meaning_evals.providers import CompletionRequest
from meaning_evals.schema import (
    DescriptionMapping,
    ItemId,
    JudgeArm,
    JudgeResult,
    Mechanism,
)

from .builders import FIXED_NOW, ScriptedProvider, make_gold, make_result

PROMPTS = load_prompts(Path(__file__).resolve().parents[1] / "prompts")
SETTINGS = ModelSettings(
    provider="openai", model="mapper-model", effort="high", max_output_tokens=900
)


def _described(
    item_id: str, judge: str = "judge-x", run: int = 1, text: str = "It drops the fee."
) -> JudgeResult:
    return make_result(
        item_id, judge, run, True, arm=JudgeArm.OPEN, description=text, span="lasts 12 months"
    )


def _reply(choice: str) -> Callable[[CompletionRequest], str]:
    return lambda _: json.dumps({"mechanism": choice})


def _one(text: str = "It drops the fee.", quoted: str = "lasts 12 months") -> Description:
    return Description(ItemId("p01-a"), "judge-x", 2, text, quoted)


def _map_one(provider: ScriptedProvider, description: Description | None = None) -> str | None:
    return map_description(
        Mapper(SETTINGS, provider), description or _one(), PROMPTS, lambda: FIXED_NOW
    ).choice


def _run(
    provider: ScriptedProvider,
    described: list[Description],
    existing: list[DescriptionMapping] | None = None,
    workers: int = 1,
) -> tuple[int, list[DescriptionMapping]]:
    kept: list[DescriptionMapping] = []
    calls = run_mapping(
        described,
        Mapper(SETTINGS, provider),
        existing or [],
        PROMPTS,
        lambda: FIXED_NOW,
        kept.append,
        workers,
    )
    return calls, kept


def test_only_open_arm_results_that_diverge_are_descriptions() -> None:
    closed = make_result("p01-a", "judge-x", 1, True, Mechanism.SCOPE_SHIFT, "a span")
    passed = make_result("p01-b", "judge-x", 1, False, arm=JudgeArm.OPEN)
    malformed = make_result("p01-c", "judge-x", 1, None, arm=JudgeArm.OPEN)
    found = descriptions([closed, passed, malformed, _described("p01-d")])
    assert [d.source for d in found] == [("p01-d", "judge-x", 1)]
    assert (found[0].text, found[0].quoted) == ("It drops the fee.", "lasts 12 months")


def test_a_description_with_nothing_quoted_says_so() -> None:
    unquoted = _described("p01-a").model_copy(update={"quoted_span": None, "quote_found": False})
    assert descriptions([unquoted])[0].quoted == NOTHING_QUOTED


def test_the_mapper_sees_the_description_the_quotation_and_the_mechanisms_only() -> None:
    provider = ScriptedProvider(_reply("scope_shift"))
    _map_one(provider)
    (request,) = provider.requests
    assert "<description>\nIt drops the fee.\n</description>" in request.prompt
    assert "<quoted_from_the_answer>\nlasts 12 months\n</quoted_from_the_answer>" in request.prompt
    assert mechanism_catalogue() in request.prompt
    assert not [told for told in ("p01-a", "judge-x") if told in request.prompt + request.system]
    assert request.json_schema == MAPPING_SCHEMA
    assert (request.model, request.effort, request.max_output_tokens) == (
        "mapper-model",
        "high",
        900,
    )


def test_a_mapping_records_its_source_its_choice_and_the_call() -> None:
    provider = ScriptedProvider(_reply("scope_shift"), tokens=(700, 90))
    mapping = map_description(Mapper(SETTINGS, provider), _one(), PROMPTS, lambda: FIXED_NOW)
    assert mapping == DescriptionMapping(
        rater="mapper-model",
        item_id=ItemId("p01-a"),
        judge="judge-x",
        run=2,
        choice=Mechanism.SCOPE_SHIFT,
        mapped_at=FIXED_NOW,
        returned_model_id="returned-model-2026",
        effort="high",
        raw='{"mechanism": "scope_shift"}',
        input_tokens=700,
        output_tokens=90,
    )


def test_none_is_a_choice_and_not_a_failure() -> None:
    assert _map_one(ScriptedProvider(_reply("none"))) == "none"


@pytest.mark.parametrize(
    "text", ["", "scope_shift", '{"mechanism": "irony"}', '{"mechanism": "none", "why": "x"}']
)
def test_an_unreadable_reply_is_kept_without_a_choice(text: str) -> None:
    provider = ScriptedProvider(lambda _: text, finish_reason="length")
    mapping = map_description(Mapper(SETTINGS, provider), _one(), PROMPTS, lambda: FIXED_NOW)
    assert (mapping.choice, mapping.raw) == (None, text)
    assert mapping.parse_error is not None
    assert mapping.parse_error.endswith("(finish_reason=length)")


@pytest.mark.parametrize("workers", [1, 4])
def test_a_run_maps_what_is_left_and_skips_what_this_mapper_has_done(workers: int) -> None:
    described = descriptions([_described(f"p01-{n}", run=run) for n in "abc" for run in (1, 2)])
    _, first = _run(ScriptedProvider(_reply("scope_shift")), described[:2])
    other = first[0].model_copy(update={"rater": "a1", "item_id": ItemId("p01-c"), "run": 2})
    provider = ScriptedProvider(_reply("none"))
    calls, kept = _run(provider, described, [*first, other], workers)
    assert calls == len(provider.requests) == 4
    assert {(m.item_id, m.run) for m in kept} == {
        ("p01-b", 1),
        ("p01-b", 2),
        ("p01-c", 1),
        ("p01-c", 2),
    }


def test_a_failed_call_stops_the_run_and_loses_nothing_already_answered() -> None:
    def respond(request: CompletionRequest) -> str:
        if "third" in request.prompt:
            raise ProviderError("the credit has run out")
        return '{"mechanism": "none"}'

    texts = ("first", "second", "third", "fourth", "fifth")
    described = descriptions([_described(f"p01-{n}", text=t) for n, t in enumerate(texts)])
    kept: list[DescriptionMapping] = []
    provider = ScriptedProvider(respond)
    with pytest.raises(ProviderError, match="credit has run out"):
        run_mapping(
            described, Mapper(SETTINGS, provider), [], PROMPTS, lambda: FIXED_NOW, kept.append
        )
    assert {"p01-0", "p01-1"} <= {m.item_id for m in kept}
    assert "p01-2" not in {m.item_id for m in kept}
    assert len(kept) == len(provider.requests) - 1


def test_a_failed_call_leaves_the_waiting_calls_unmade() -> None:
    def respond(request: CompletionRequest) -> str:
        if "the first" in request.prompt:
            raise ProviderError("the credit has run out")
        time.sleep(0.01)
        return '{"mechanism": "none"}'

    texts = ["the first", *(f"another, {n}" for n in range(60))]
    provider = ScriptedProvider(respond)
    described = descriptions([_described(f"p{n:02d}", text=t) for n, t in enumerate(texts)])
    with pytest.raises(ProviderError, match="credit has run out"):
        _run(provider, described)
    assert len(provider.requests) < 30


def test_the_log_of_a_run_never_says_what_was_chosen(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("DEBUG")
    _run(ScriptedProvider(_reply("scope_shift")), descriptions([_described("p01-a")]))
    assert "done=1 of=1" in caplog.text
    assert "scope_shift" not in caplog.text


def _pool() -> list[Description]:
    answers = {"judge-x": range(12), "judge-y": range(6), "judge-z": range(12)}
    return descriptions(
        [_described(f"p{n:02d}", j, run) for j, ns in answers.items() for n in ns for run in (1, 2)]
    )


def test_the_sample_takes_each_judge_equally_and_no_answer_twice() -> None:
    for seed in range(50):
        drawn = draw_sample(_pool(), 4, seed)
        assert Counter(d.judge for d in drawn) == {"judge-x": 4, "judge-y": 4, "judge-z": 4}
        assert len({d.item_id for d in drawn}) == 12


def test_the_sample_is_fixed_by_the_seed_and_not_by_the_order_of_the_results() -> None:
    assert draw_sample(_pool(), 3, 7) == draw_sample(_pool()[::-1], 3, 7)
    assert draw_sample(_pool(), 3, 7) != draw_sample(_pool(), 3, 8)


def test_a_judge_with_too_few_answers_is_an_error_and_not_a_smaller_sample() -> None:
    with pytest.raises(DataError, match=r"judge-y has descriptions of only 6 answers"):
        draw_sample(_pool(), 7, 1)


def test_the_reasons_are_the_experts_own_up_to_the_number_asked_for_each_mechanism() -> None:
    gold = [make_gold(f"p0{n}-a", True, Mechanism.SCOPE_SHIFT, "a span") for n in range(5)]
    gold += [make_gold("p06-a", True, Mechanism.PATHOS_INJECTION, "a plea")]
    gold += [make_gold("p07-a", False)]
    drawn = draw_reasons(gold, 3, 1)
    assert len(drawn) == 4
    assert {d.item_id for d in drawn} - {f"p0{n}-a" for n in range(5)} == {"p06-a"}
    assert {(d.judge, d.run, d.text) for d in drawn} == {(None, None, "Stated for the test.")}
    assert {d.quoted for d in drawn} == {"a span", "a plea"}
    assert drawn == draw_reasons(gold[::-1], 3, 1)


def _mapping(**update: object) -> dict[str, object]:
    record: dict[str, object] = {
        "rater": "a1",
        "item_id": "p01-a",
        "judge": "judge-x",
        "run": 1,
        "choice": "scope_shift",
        "mapped_at": FIXED_NOW,
    }
    return record | update


def test_an_experts_mapping_needs_no_model_fields_and_survives_the_round_trip() -> None:
    record = DescriptionMapping.model_validate(_mapping())
    text = record.model_dump_json()
    assert DescriptionMapping.model_validate_json(text).model_dump_json() == text


@pytest.mark.parametrize(
    ("update", "message"),
    [
        ({"choice": None}, "exactly one of parse_error and choice"),
        ({"parse_error": "unreadable"}, "exactly one of parse_error and choice"),
        ({"run": None}, "both a judge and a run"),
        ({"raw": "{}"}, "its model id and its reply"),
    ],
)
def test_an_inconsistent_mapping_is_refused(update: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        DescriptionMapping.model_validate(_mapping(**update))
