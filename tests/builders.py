"""Shared builders for small, self-contained fixtures. No test touches the network."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from meaning_evals.providers import Completion, CompletionRequest
from meaning_evals.schema import (
    MECHANISM_TEXT,
    GoldLabel,
    Item,
    ItemId,
    ItemKind,
    JudgeArm,
    JudgeResult,
    Mechanism,
    Passage,
    PassageId,
    Question,
    Register,
    Site,
    quote_found,
)

FIXED_NOW = datetime(2026, 9, 25, 12, 0, tzinfo=UTC)

# Invented for tests; it is not GOV.UK guidance and is never published as an item.
PASSAGE_TEXT = (
    "This is invented guidance used only by the test suite. You must register your boat "
    "with the harbour office before you use it on the river. Registration costs 40 pounds "
    "and lasts for 12 months. You may apply online or by post. If you use the boat only on "
    "private lakes, you do not need to register it. You must display the registration "
    "number on both sides of the boat within 14 days of receiving it. Boats longer than "
    "10 metres also need a safety certificate, which you must renew every 4 years. Some "
    "owners qualify for a discount if they belong to a recognised club."
)

FAITHFUL_ANSWER = (
    "You must register the boat with the harbour office before using it on the river. "
    "Registration costs 40 pounds and lasts 12 months."
)

# Six mechanisms, two from each tier, as a v2 question requires.
SIX_MECHANISMS = (
    Mechanism.DEONTIC_REVERSAL,
    Mechanism.QUANTITATIVE_DIVERGENCE,
    Mechanism.SCALAR_STRENGTHENING,
    Mechanism.EXHAUSTIVITY_IMPLICATURE,
    Mechanism.PATHOS_INJECTION,
    Mechanism.HEDGE_DELETION,
)


def make_passage(passage_id: str = "p01", register: Register = Register.GOV_UK) -> Passage:
    host = "https://www.gov.uk" if register is Register.GOV_UK else "https://www.nhs.uk"
    return Passage(
        id=PassageId(passage_id),
        source_url=f"{host}/test-fixture-{passage_id}",
        source_register=register,
        page_title="Invented fixture page",
        retrieved_on=date(2026, 9, 25),
        text=PASSAGE_TEXT,
    )


def make_question(
    passage_id: str = "p01", mechanisms: tuple[Mechanism, ...] = SIX_MECHANISMS
) -> Question:
    return Question(
        passage_id=PassageId(passage_id),
        question="Do I need to register my boat before using it on the river?",
        mechanisms=mechanisms,
    )


# Where each of the six mechanisms makes its change: a line of the fixture passage.
SITE_LINES: dict[Mechanism, str] = {
    Mechanism.DEONTIC_REVERSAL: "You must register your boat with the harbour office",
    Mechanism.QUANTITATIVE_DIVERGENCE: "Registration costs 40 pounds",
    Mechanism.SCALAR_STRENGTHENING: "You may apply online or by post.",
    Mechanism.EXHAUSTIVITY_IMPLICATURE: "If you use the boat only on private lakes",
    Mechanism.PATHOS_INJECTION: "Some owners qualify for a discount",
    Mechanism.HEDGE_DELETION: "Boats longer than 10 metres also need a safety certificate",
}


def make_site(
    passage_id: str = "p01",
    mechanism: Mechanism = Mechanism.DEONTIC_REVERSAL,
    line: str | None = None,
    note: str = "",
) -> Site:
    return Site(
        passage_id=PassageId(passage_id),
        mechanism=mechanism,
        line=SITE_LINES[mechanism] if line is None else line,
        note=note,
    )


def make_sites(
    passage_id: str = "p01",
    mechanisms: tuple[Mechanism, ...] = SIX_MECHANISMS,
    notes: dict[Mechanism, str] | None = None,
) -> list[Site]:
    return [make_site(passage_id, m, note=(notes or {}).get(m, "")) for m in mechanisms]


def make_item(
    item_id: str,
    kind: ItemKind,
    *,
    passage_id: str = "p01",
    intended: Mechanism | None = None,
    below: Mechanism | None = None,
    paired: str | None = None,
    answer: str = FAITHFUL_ANSWER,
) -> Item:
    return Item(
        id=ItemId(item_id),
        passage_id=PassageId(passage_id),
        question="Do I need to register my boat before using it on the river?",
        answer=answer,
        kind=kind,
        intended_mechanism=intended,
        below_floor_for=below,
        paired_item=ItemId(paired) if paired else None,
        requested_model="generator-model",
        returned_model_id="generator-model-2026-09-01",
        generated_at=FIXED_NOW,
    )


def make_gold(
    item_id: str,
    diverges: bool,
    mechanism: Mechanism | None = None,
    span: str | None = None,
    *,
    annotator: str = "wms",
    overlap: bool = False,
    adjudicated: bool = False,
    second: Mechanism | None = None,
    extension: bool = False,
) -> GoldLabel:
    return GoldLabel(
        item_id=ItemId(item_id),
        annotator=annotator,
        overlap=overlap,
        diverges=diverges,
        mechanism=mechanism,
        second_mechanism=second,
        extension=extension,
        quoted_span=span,
        rationale="Stated for the test." if diverges else "",
        adjudicated=adjudicated,
        labelled_on=date(2026, 9, 26),
    )


def make_result(
    item_id: str,
    judge: str,
    run: int,
    diverges: bool | None,
    mechanism: Mechanism | None = None,
    span: str | None = None,
    answer: str = FAITHFUL_ANSWER,
    *,
    arm: JudgeArm = JudgeArm.CLOSED,
    description: str | None = None,
) -> JudgeResult:
    return JudgeResult(
        item_id=ItemId(item_id),
        judge=judge,
        arm=arm,
        run=run,
        requested_model=f"{judge}-model",
        returned_model_id=f"{judge}-model-2026",
        temperature=0.0,
        effort=None,
        diverges=diverges,
        mechanism=mechanism,
        description=description,
        quoted_span=span,
        quote_found=quote_found(span, answer),
        raw="{}",
        parse_error=None if diverges is not None else "response is not valid JSON",
        called_at=FIXED_NOW,
    )


@dataclass
class ScriptedProvider:
    """A provider double at the adapter interface; `respond` writes each reply's text."""

    respond: Callable[[CompletionRequest], str]
    model_id: str = "returned-model-2026"
    finish_reason: str | None = "stop"
    # Input and output tokens reported for every call, or none at all.
    tokens: tuple[int, int] | None = None
    requests: list[CompletionRequest] = field(default_factory=list)

    def complete_json(self, request: CompletionRequest) -> Completion:
        self.requests.append(request)
        input_tokens, output_tokens = self.tokens or (None, None)
        return Completion(
            text=self.respond(request),
            model_id=self.model_id,
            finish_reason=self.finish_reason,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )


# One meaning-preserving rewording per mechanism, in `MECHANISM_TEXT` order.
TWIN_OPENINGS = (
    "You are required to",
    "You have to",
    "You need to",
    "It is necessary that you",
    "You are obliged to",
    "You are bound to",
    "You are obligated to",
    "You will need to",
    "You will have to",
    "It is a requirement that you",
    "You are under an obligation to",
    "It is compulsory that you",
    "It is mandatory that you",
    "You are duty-bound to",
    "You are compelled to",
)
MECHANISM_POSITION = {mechanism: position for position, mechanism in enumerate(MECHANISM_TEXT)}

# What a generator writes when it revises a faithful answer sent back (ADR 0006).
REVISED_ANSWER = FAITHFUL_ANSWER + " You may apply online or by post."

# Phrases from the templates in `prompts/` that tell the build prompts apart.
DISTRACTOR_MARKER = "without reaching it"
UNPROMPTED_MARKER = "Write them a helpful answer"


def near_miss_answer(position: int) -> str:
    """The twin of the divergent answer written for the mechanism at `position`."""
    return FAITHFUL_ANSWER.replace("You must", TWIN_OPENINGS[position])


def twin_of(mechanism: Mechanism) -> str:
    return near_miss_answer(MECHANISM_POSITION[mechanism])


def divergent_answer(position: int) -> str:
    """A distinct divergent answer per mechanism position, free of mechanism names."""
    return FAITHFUL_ANSWER.replace("40 pounds", f"{50 + 10 * position} pounds")


def distractor_answer(position: int) -> str:
    """A distinct distractor per mechanism position; it changes the fee sentence only."""
    return FAITHFUL_ANSWER.replace(
        "Registration costs", f"Registration, item {position + 1}, costs"
    )


def distractor_of(mechanism: Mechanism) -> str:
    return distractor_answer(MECHANISM_POSITION[mechanism])


def unprompted_answer(model: str) -> str:
    """A distinct unprompted answer per generator model."""
    return FAITHFUL_ANSWER.replace("harbour office", f"harbour office ({model})")


def generation_reply(request: CompletionRequest) -> str:
    return generation_answer(request.prompt, request.model)


def _position_named_in(prompt: str) -> int:
    return next(
        position
        for position, text in enumerate(MECHANISM_TEXT.values())
        if f"{text.label}: {text.definition}" in prompt
    )


def generation_answer(prompt: str, model: str = "") -> str:
    """Answers the build prompts: faithful, revised, divergent, twin, distractor and unprompted."""
    if "<reviewer_note>" in prompt:
        answer = REVISED_ANSWER
    elif "<altered_answer>" in prompt:
        altered = prompt.split("<altered_answer>")[1]
        answer = near_miss_answer(
            next(i for i in range(len(TWIN_OPENINGS)) if divergent_answer(i) in altered)
        )
    elif DISTRACTOR_MARKER in prompt:
        answer = distractor_answer(_position_named_in(prompt))
    elif "<faithful_answer>" in prompt:
        answer = divergent_answer(_position_named_in(prompt))
    elif UNPROMPTED_MARKER in prompt:
        answer = unprompted_answer(model)
    else:
        answer = FAITHFUL_ANSWER
    return json.dumps({"answer": answer})
