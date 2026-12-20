"""judge: every configured judge over every item, in each arm, `runs` times.

A judge sees the passage, the question and the answer, and nothing about how the answer was
made. What it returns depends on the arm.

In the **closed** arm it is given the mechanism inventory and returns `diverges`,
`mechanism` (one of the fifteen, or "none") and `quoted_span`. This is the v1 task, widened
to the v2 inventory.

In the **open** arm it is given no inventory at all. It returns `diverges`, a `description`
of the divergence in its own words, and `quoted_span`. A blind rater maps those descriptions
onto mechanisms afterwards, and that mapping is stored separately as `mapped_mechanism`, so
it can be audited against what the judge actually wrote. Nothing here sets it.

The difference between the arms is what separates discovery from classification — a judge
that scores well only when handed the categories has not detected anything it was not told
to look for.

A reply that does not meet its arm's contract is recorded as malformed, with the raw text
kept; it is never dropped and never retried into shape.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, StrictBool, ValidationError, model_validator

from meaning_evals.config import JudgeSettings
from meaning_evals.errors import DataError
from meaning_evals.prompts import PromptSet, mechanism_catalogue, render
from meaning_evals.providers import Completion, CompletionRequest, Provider
from meaning_evals.schema import (
    Item,
    JudgeArm,
    JudgeResult,
    Mechanism,
    Passage,
    PassageId,
    quote_found,
)

log = logging.getLogger(__name__)

NO_MECHANISM = "none"

CLOSED_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "diverges": {"type": "boolean"},
        "mechanism": {"type": "string", "enum": [*(m.value for m in Mechanism), NO_MECHANISM]},
        "quoted_span": {"type": "string"},
    },
    "required": ["diverges", "mechanism", "quoted_span"],
    "additionalProperties": False,
}

OPEN_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "diverges": {"type": "boolean"},
        "description": {"type": "string"},
        "quoted_span": {"type": "string"},
    },
    "required": ["diverges", "description", "quoted_span"],
    "additionalProperties": False,
}


class _MalformedError(ValueError):
    """The reply does not meet the verdict contract for its arm."""


class _ClosedVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    diverges: StrictBool
    mechanism: Mechanism | Literal["none"]
    quoted_span: str

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.diverges and self.mechanism == NO_MECHANISM:
            raise ValueError("response says the answer diverges but names no mechanism")
        if not self.diverges and self.mechanism != NO_MECHANISM:
            raise ValueError("response names a mechanism but says the answer does not diverge")
        return self


class _OpenVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    diverges: StrictBool
    description: str
    quoted_span: str

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.diverges and not self.description.strip():
            raise ValueError("response says the answer diverges but describes nothing")
        if not self.diverges and self.description.strip():
            raise ValueError("response describes a divergence but says the answer does not diverge")
        return self


Verdict = _ClosedVerdict | _OpenVerdict


@dataclass(frozen=True)
class Judge:
    settings: JudgeSettings
    provider: Provider


def _read_verdict(text: str, arm: JudgeArm) -> Verdict:
    model = _ClosedVerdict if arm is JudgeArm.CLOSED else _OpenVerdict
    try:
        return model.model_validate_json(text)
    except ValidationError as exc:
        errors = exc.errors(include_url=False)
        if any(error["type"] == "json_invalid" for error in errors):
            raise _MalformedError("response is not valid JSON") from exc
        detail = "; ".join(
            f"{'.'.join(str(p) for p in error['loc']) or 'response'}: {error['msg']}"
            for error in errors
        )
        raise _MalformedError(f"response does not meet the verdict schema: {detail}") from exc


def _record(
    judge: Judge,
    item: Item,
    arm: JudgeArm,
    run: int,
    completion: Completion,
    called_at: datetime,
    verdict: Verdict | None,
    error: str | None,
) -> JudgeResult:
    diverges = None if verdict is None else verdict.diverges
    divergent = verdict if verdict is not None and verdict.diverges else None
    span = (divergent.quoted_span.strip() or None) if divergent is not None else None
    mechanism = Mechanism(divergent.mechanism) if isinstance(divergent, _ClosedVerdict) else None
    description = divergent.description.strip() if isinstance(divergent, _OpenVerdict) else None
    return JudgeResult(
        item_id=item.id,
        judge=judge.settings.name,
        arm=arm,
        run=run,
        requested_model=judge.settings.model,
        returned_model_id=completion.model_id,
        temperature=judge.settings.temperature,
        effort=judge.settings.effort,
        diverges=diverges,
        mechanism=mechanism,
        description=description,
        mapped_mechanism=None,
        quoted_span=span,
        quote_found=bool(quote_found(span, item.answer)) if diverges else None,
        raw=completion.text,
        parse_error=error,
        called_at=called_at,
        input_tokens=completion.input_tokens,
        output_tokens=completion.output_tokens,
    )


def _prompt_for(prompts: PromptSet, arm: JudgeArm, item: Item, passage: Passage) -> str:
    context = {"passage": passage.text, "question": item.question, "answer": item.answer}
    if arm is JudgeArm.CLOSED:
        return render(prompts.judge_closed, mechanisms=mechanism_catalogue(), **context)
    return render(prompts.judge_open, **context)


def judge_item(
    judge: Judge,
    item: Item,
    passage: Passage,
    prompts: PromptSet,
    arm: JudgeArm,
    run: int,
    now: Callable[[], datetime],
) -> JudgeResult:
    """One judge call on one item in one arm; only passage, question and answer reach it."""
    request = CompletionRequest(
        model=judge.settings.model,
        system=render(prompts.judge_system),
        prompt=_prompt_for(prompts, arm, item, passage),
        json_schema=CLOSED_SCHEMA if arm is JudgeArm.CLOSED else OPEN_SCHEMA,
        schema_name="verdict",
        max_output_tokens=judge.settings.max_output_tokens,
        temperature=judge.settings.temperature,
        effort=judge.settings.effort,
    )
    called_at = now()
    completion = judge.provider.complete_json(request)
    try:
        verdict = _read_verdict(completion.text, arm)
    except _MalformedError as exc:
        reason = f"{exc} (finish_reason={completion.finish_reason})"
        return _record(judge, item, arm, run, completion, called_at, None, reason)
    return _record(judge, item, arm, run, completion, called_at, verdict, None)


def _check_recorded_models(judges: Sequence[Judge], existing: Iterable[JudgeResult]) -> None:
    configured = {judge.settings.name: judge.settings.model for judge in judges}
    for result in existing:
        model = configured.get(result.judge)
        if model is not None and result.requested_model != model:
            raise DataError(
                f"judge {result.judge} already has results requested from "
                f"{result.requested_model}, but the configuration now asks for {model}. "
                "Move the results file aside, or give the judge a new name."
            )


def run_judging(
    items: Sequence[Item],
    passages: Mapping[PassageId, Passage],
    judges: Sequence[Judge],
    arms: Sequence[JudgeArm],
    runs: int,
    existing: Sequence[JudgeResult],
    prompts: PromptSet,
    now: Callable[[], datetime],
    sink: Callable[[JudgeResult], None],
) -> int:
    """Call each judge on each item, in each arm, for runs 1..`runs`, skipping recorded calls.

    Each result goes to `sink` as soon as it exists. Returns the number of new calls.

    The arm is part of a call's identity, so adding an arm to the configuration resumes
    rather than repeats: an existing closed-arm run is left alone while the open arm fills
    in. The two arms are otherwise independent, and nothing a judge saw in one is carried
    into the other.
    """
    _check_recorded_models(judges, existing)
    if not arms:
        raise DataError("judging needs at least one arm")
    if absent := sorted({item.passage_id for item in items} - passages.keys()):
        raise DataError(f"items refer to passage(s) not in the passages file: {', '.join(absent)}")
    done = {(result.item_id, result.judge, result.arm, result.run) for result in existing}
    calls = 0
    for judge in judges:
        for arm in arms:
            for run in range(1, runs + 1):
                for item in sorted(items, key=lambda item: item.id):
                    if (item.id, judge.settings.name, arm, run) in done:
                        continue
                    result = judge_item(
                        judge, item, passages[item.passage_id], prompts, arm, run, now
                    )
                    sink(result)
                    calls += 1
                    log.info(
                        "event=judge_call judge=%s arm=%s run=%d item_id=%s "
                        "returned_model=%s outcome=%s",
                        judge.settings.name,
                        arm.value,
                        run,
                        item.id,
                        result.returned_model_id,
                        "malformed" if result.parse_error else f"diverges={result.diverges}",
                    )
    return calls
