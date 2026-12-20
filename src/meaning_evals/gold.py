"""import-gold: a worksheet's exported JSON, validated, as that annotator's gold labels.

Every problem in the export is collected and reported together, so one pass fixes them all.
A quoted span must occur verbatim in the answer it quotes.

An export carries the name of the annotator who produced it, and the import refuses a name
that does not match the one asked for: two annotators' labels in one file under one name
would silently destroy the agreement figure, and the mistake is easy to make when both
worksheets look alike.

A label is marked `overlap` when its item is in the subset both annotators label. That
subset is recomputed from the items rather than stored, so it cannot drift out of step with
them. An export from the second annotator that contains an item outside the subset is
refused: it means their worksheet was built from a different item set than the one being
imported against.

Labels from each annotator are kept side by side in `gold.jsonl`; nothing here merges or
adjudicates them. Adjudication happens after agreement has been computed and recorded.

Rulings are imported the same way, from the adjudication sheet's export (ADR 0009). They are
filed under `ADJUDICATOR` and nowhere else, marked adjudicated, and must cover exactly the
items to adjudicate: one missing or one extra means the sheet and the gold file disagree
about which items those are.

From version 3 an export carries each label's second mechanism and extension flag, the two
ways an annotator sends a label to adjudication. A version 2 export is refused: its worksheet
had no place for either, so a label it carries may be missing one.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, StrictBool, ValidationError

from meaning_evals.adjudication import ADJUDICATOR
from meaning_evals.errors import DataError
from meaning_evals.schema import GoldLabel, Item, ItemId, Mechanism, quote_found


class _Exported(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExportedLabel(_Exported):
    item_id: ItemId
    diverges: StrictBool
    mechanism: Mechanism | None
    second_mechanism: Mechanism | None
    extension: StrictBool
    quoted_span: str | None
    rationale: str
    labelled_at: AwareDatetime


class WorksheetExport(_Exported):
    format: Literal["meaning-evals-gold"]
    version: Literal[3]
    seed: int
    annotator: str
    labels: tuple[ExportedLabel, ...]


def _parse(text: str) -> WorksheetExport:
    try:
        return WorksheetExport.model_validate_json(text)
    except ValidationError as exc:
        first = exc.errors(include_url=False)[0]
        where = ".".join(str(part) for part in first["loc"]) or "document"
        raise DataError(
            f"the file is not a meaning-evals worksheet export ({where}: {first['msg']})"
        ) from exc


def _gold(
    label: ExportedLabel, item: Item, annotator: str, overlap: bool, adjudicated: bool
) -> GoldLabel:
    span = label.quoted_span.strip() if label.quoted_span is not None else None
    gold = GoldLabel(
        item_id=label.item_id,
        annotator=annotator,
        overlap=overlap,
        diverges=label.diverges,
        mechanism=label.mechanism,
        second_mechanism=label.second_mechanism,
        extension=label.extension,
        quoted_span=span,
        rationale=label.rationale.strip(),
        labelled_on=label.labelled_at.astimezone(UTC).date(),
        adjudicated=adjudicated,
    )
    if gold.quoted_span is not None and not quote_found(gold.quoted_span, item.answer):
        raise ValueError("the quoted span does not occur verbatim in the answer")
    return gold


def import_gold(
    text: str,
    items: Sequence[Item],
    annotator: str,
    overlap_ids: frozenset[ItemId],
    *,
    overlap_only: bool = False,
    adjudicating: frozenset[ItemId] | None = None,
) -> list[GoldLabel]:
    """Validate a worksheet export against the current items and return its gold labels.

    `annotator` is the name the labels are filed under, and must match the one in the export.
    `overlap_ids` is the subset both annotators label, recomputed from the items.
    `overlap_only` is set when importing the second annotator's sheet, which should contain
    nothing outside that subset. `adjudicating` is set when importing rulings: the items to
    adjudicate, every one of which must be ruled on, and nothing else.
    """
    if adjudicating is not None and annotator.strip() != ADJUDICATOR:
        raise DataError(f"rulings are filed under {ADJUDICATOR!r}, not {annotator!r}")
    if adjudicating is None and annotator.strip() == ADJUDICATOR:
        raise DataError(f"only rulings are filed under {ADJUDICATOR!r}; import them as rulings")
    export = _parse(text)
    if export.annotator.strip() != annotator.strip():
        raise DataError(
            f"the export was produced by {export.annotator!r}, but is being imported as "
            f"{annotator!r}; import it under its own annotator, or re-export it"
        )
    by_id = {item.id: item for item in items}
    labels: list[GoldLabel] = []
    problems: list[str] = []
    seen: set[ItemId] = set()
    for label in export.labels:
        if label.item_id in seen:
            problems.append(f"{label.item_id}: labelled twice")
            continue
        seen.add(label.item_id)
        if label.item_id not in by_id:
            problems.append(f"{label.item_id}: not in items.jsonl")
            continue
        if overlap_only and label.item_id not in overlap_ids:
            problems.append(f"{label.item_id}: outside the overlap subset")
            continue
        if adjudicating is not None and label.item_id not in adjudicating:
            problems.append(f"{label.item_id}: not among the items to adjudicate")
            continue
        try:
            overlap = label.item_id in overlap_ids
            ruled = adjudicating is not None
            labels.append(_gold(label, by_id[label.item_id], annotator, overlap, ruled))
        except ValidationError as exc:
            reasons = "; ".join(str(e["msg"]) for e in exc.errors(include_url=False))
            problems.append(f"{label.item_id}: {reasons}")
        except ValueError as exc:
            problems.append(f"{label.item_id}: {exc}")
    if adjudicating is not None:
        problems += [f"{item_id}: no ruling" for item_id in sorted(adjudicating - seen)]
    if problems:
        listed = "\n".join(f"- {problem}" for problem in problems)
        raise DataError(f"the export has {len(problems)} problem(s):\n{listed}")
    return sorted(labels, key=lambda gold: (gold.item_id, gold.annotator))
