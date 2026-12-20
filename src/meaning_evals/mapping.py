"""map: each description a judge wrote in the open arm, read as one of the mechanisms.

Without the inventory a judge says in its own words how an answer diverges. A model that
neither judged nor wrote any answer reads each description and names the mechanism it
describes, or says that none fits (ADR 0011). It is shown the description and the words the
judge quoted, and nothing else: given the passage or the whole answer it could find the
divergence for itself, and the result would measure the mapper rather than the judge. The
judge's name, the run and the gold label stay in the record of the call and out of the prompt.

The expert maps a sample of the same descriptions from the same two texts, without seeing
the model's choices. The sample is drawn from the judges' results and a seed alone, so it is
the same whenever it is drawn, and it never shows one answer twice.

Nothing logged here says what was chosen, since the expert may not have mapped his yet.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from meaning_evals.config import ModelSettings
from meaning_evals.errors import DataError, ProviderError
from meaning_evals.prompts import PromptSet, mechanism_catalogue, render
from meaning_evals.providers import CompletionRequest, Provider
from meaning_evals.schema import (
    DescriptionMapping,
    GoldLabel,
    ItemId,
    JudgeArm,
    JudgeResult,
    Mechanism,
)

log = logging.getLogger(__name__)

NONE_FITS: Literal["none"] = "none"
NOTHING_QUOTED = "(nothing was quoted)"
PROGRESS_EVERY = 100
MAPPING_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "mechanism": {"type": "string", "enum": [*(m.value for m in Mechanism), NONE_FITS]},
    },
    "required": ["mechanism"],
    "additionalProperties": False,
}

Source = tuple[ItemId, str | None, int | None]


class _Choice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mechanism: Mechanism | Literal["none"]


@dataclass(frozen=True)
class Description:
    """The two texts a rater reads, and the source it is not told.

    `judge` and `run` are None where the text is the expert's reason for his own label.
    """

    item_id: ItemId
    judge: str | None
    run: int | None
    text: str
    quoted: str

    @property
    def source(self) -> Source:
        return self.item_id, self.judge, self.run

    def order(self) -> tuple[str, str, int]:
        return self.item_id, self.judge or "", self.run or 0


@dataclass(frozen=True)
class Mapper:
    settings: ModelSettings
    provider: Provider


def source_of(mapping: DescriptionMapping) -> Source:
    return mapping.item_id, mapping.judge, mapping.run


def descriptions(results: Iterable[JudgeResult]) -> list[Description]:
    """Every description the judges wrote: one for each open-arm result that diverges."""
    found = [
        Description(
            item_id=result.item_id,
            judge=result.judge,
            run=result.run,
            text=result.description or "",
            quoted=result.quoted_span or NOTHING_QUOTED,
        )
        for result in results
        if result.arm is JudgeArm.OPEN and result.diverges
    ]
    return sorted(found, key=Description.order)


def draw_sample(described: Sequence[Description], per_judge: int, seed: int) -> list[Description]:
    """`per_judge` descriptions from each judge, at random, with no answer appearing twice.

    The judge with the fewest to offer draws first, so that the others cannot leave it short.
    """
    pools: dict[str, list[Description]] = {}
    for description in sorted(described, key=Description.order):
        pools.setdefault(description.judge or "", []).append(description)
    rng = random.Random(f"{seed}\x1fmapping")  # noqa: S311 - reproducible, not a secret
    used: set[ItemId] = set()
    drawn: list[Description] = []
    for judge in sorted(pools, key=lambda name: (len(pools[name]), name)):
        pool = pools[judge]
        rng.shuffle(pool)
        own: list[Description] = []
        for description in pool:
            if len(own) == per_judge:
                break
            if description.item_id not in used:
                used.add(description.item_id)
                own.append(description)
        if len(own) < per_judge:
            raise DataError(
                f"judge {judge} has descriptions of only {len(own)} answers not already in "
                f"the sample; {per_judge} were asked for"
            )
        drawn += own
    return drawn


def draw_reasons(gold: Iterable[GoldLabel], per_mechanism: int, seed: int) -> list[Description]:
    """The expert's reasons for his divergent labels, up to `per_mechanism` for each mechanism.

    `gold` is settled, one label for each item. These are the trial's known answers.
    """
    by_mechanism: dict[Mechanism, list[GoldLabel]] = {mechanism: [] for mechanism in Mechanism}
    for label in sorted(gold, key=lambda label: label.item_id):
        if label.mechanism is not None:
            by_mechanism[label.mechanism].append(label)
    rng = random.Random(f"{seed}\x1freasons")  # noqa: S311 - reproducible, not a secret
    return sorted(
        (
            Description(
                item_id=label.item_id,
                judge=None,
                run=None,
                text=label.rationale.strip(),
                quoted=label.quoted_span or NOTHING_QUOTED,
            )
            for labels in by_mechanism.values()
            for label in rng.sample(labels, min(per_mechanism, len(labels)))
        ),
        key=Description.order,
    )


def map_description(
    mapper: Mapper,
    description: Description,
    prompts: PromptSet,
    now: Callable[[], datetime],
) -> DescriptionMapping:
    """One call on one description; only its two texts reach the model."""
    settings = mapper.settings
    request = CompletionRequest(
        model=settings.model,
        system=render(prompts.mapper_system),
        prompt=render(
            prompts.map_description,
            mechanisms=mechanism_catalogue(),
            description=description.text,
            quoted=description.quoted,
        ),
        json_schema=MAPPING_SCHEMA,
        schema_name="mapping",
        max_output_tokens=settings.max_output_tokens,
        temperature=settings.temperature,
        effort=settings.effort,
    )
    mapped_at = now()
    completion = mapper.provider.complete_json(request)
    choice: Mechanism | Literal["none"] | None = None
    error = None
    try:
        choice = _Choice.model_validate_json(completion.text).mechanism
    except ValidationError as exc:
        reason = exc.errors(include_url=False)[0]["msg"]
        error = f"unreadable reply: {reason} (finish_reason={completion.finish_reason})"
    return DescriptionMapping(
        rater=settings.model,
        item_id=description.item_id,
        judge=description.judge,
        run=description.run,
        choice=choice,
        mapped_at=mapped_at,
        returned_model_id=completion.model_id,
        effort=settings.effort,
        raw=completion.text,
        parse_error=error,
        input_tokens=completion.input_tokens,
        output_tokens=completion.output_tokens,
    )


def run_mapping(
    described: Sequence[Description],
    mapper: Mapper,
    existing: Iterable[DescriptionMapping],
    prompts: PromptSet,
    now: Callable[[], datetime],
    sink: Callable[[DescriptionMapping], None],
    workers: int = 1,
) -> int:
    """Map every description `mapper` has not mapped yet; returns the number of new calls.

    Up to `workers` calls are in flight at once, and each result goes to `sink`, in this
    thread, as soon as it exists. A failed call stops the run once the calls already in
    flight have been recorded, so nothing paid for is lost and a second run resumes.
    """
    rater = mapper.settings.model
    done = {source_of(mapping) for mapping in existing if mapping.rater == rater}
    waiting = [description for description in described if description.source not in done]
    calls, failure = 0, None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(map_description, mapper, d, prompts, now) for d in waiting]
        for future in as_completed(futures):
            if future.cancelled():
                continue
            try:
                mapping = future.result()
            except ProviderError as exc:
                failure = failure or exc
                for other in futures:
                    other.cancel()
                continue
            sink(mapping)
            calls += 1
            if calls % PROGRESS_EVERY == 0 or calls == len(waiting):
                log.info("event=mapping rater=%s done=%d of=%d", rater, calls, len(waiting))
    if failure is not None:
        raise failure
    return calls
