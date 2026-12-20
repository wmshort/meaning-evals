"""The faithful answers William sent back, each with his note, for a revised build (ADR 0006).

William checks each faithful answer on the review page and exports his verdicts as JSON. An
answer marked Rebuild is written again by the model that wrote it, from a prompt that shows
it the rejected answer and his note. This module reads the export and pairs each Rebuild
verdict with the stored item it was given on.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from meaning_evals.errors import DataError
from meaning_evals.schema import Item, ItemId, ItemKind, PassageId

REVIEW_FORMAT = "meaning-evals-faithful-review"


class _Verdict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    item_id: ItemId = Field(min_length=1)
    passage_id: PassageId = Field(min_length=1)
    answer_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    verdict: Literal["faithful", "rebuild"]
    note: str
    checked_at: AwareDatetime


class _Review(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    format: Literal["meaning-evals-faithful-review"]
    version: Literal[1]
    exported_at: AwareDatetime
    items: list[_Verdict]


@dataclass(frozen=True)
class Revision:
    """A faithful answer sent back, and William's note saying what is wrong with it."""

    earlier: Item
    note: str


def read_revisions(text: str, items: Sequence[Item]) -> dict[PassageId, Revision]:
    """Each passage whose faithful answer the review sends back, with the answer and the note.

    `text` is the review page's JSON export; `items` is the items file as it stands. Linear
    in the number of items and verdicts.
    """
    try:
        review = _Review.model_validate_json(text)
    except ValidationError as exc:
        raise DataError(f"the review export is not a {REVIEW_FORMAT} file: {exc}") from exc
    by_id = {item.id: item for item in items}
    revisions: dict[PassageId, Revision] = {}
    for verdict in review.items:
        if verdict.verdict == "rebuild":
            earlier = _checked_item(verdict, by_id)
            revisions[earlier.passage_id] = Revision(earlier=earlier, note=verdict.note.strip())
    if not revisions:
        raise DataError("the review sends no answer back, so there is nothing to revise")
    return revisions


def _checked_item(verdict: _Verdict, by_id: Mapping[ItemId, Item]) -> Item:
    """The stored item `verdict` was given on, unless its answer is gone, changed or unnoted.

    The note says what is wrong with one text. Applied to any other text it would mislead
    the model, so the answer's digest must match the one the page recorded.
    """
    name = f"the review's answer {verdict.item_id}"
    item = by_id.get(verdict.item_id)
    if item is None:
        raise DataError(f"the review sends back {verdict.item_id}, which is not in the items file")
    if item.kind is not ItemKind.FAITHFUL:
        raise DataError(f"{name}: {item.id} is a {item.kind} item, not a faithful answer")
    if item.passage_id != verdict.passage_id:
        raise DataError(
            f"{name}: {item.id} belongs to passage {item.passage_id}, not {verdict.passage_id}"
        )
    if hashlib.sha256(item.answer.encode()).hexdigest() != verdict.answer_sha256:
        raise DataError(f"{name}: {verdict.item_id} has changed since it was checked")
    if not verdict.note.strip():
        raise DataError(f"{name}: {verdict.item_id} is sent back without a note")
    return item
