"""adjudication: the overlap items the two annotators disagree on, and how they are shown.

Agreement is computed and recorded first (ADR 0008). Each overlap item on which the two
annotators' labels then differ, in the verdict or in the first mechanism, is ruled on once,
and nothing else is: a label flagged with a second mechanism or as an extension stays as it
was given and is scored under ADR 0003 (ADR 0009). The ruling is a third gold label, filed
under `ADJUDICATOR` and marked adjudicated, beside the annotators' two, which stay unchanged
so that figures before and after adjudication can both be shown (`PASSAGES.md` § The freeze).

The items are recomputed from the gold file, as the overlap is recomputed from the items, so
the sheet and the import arrive at the same set without passing a file between them. Rulings
already imported are set aside first, and the set does not change once they exist.

The adjudicator sees the two labels as A and B, in an order drawn for each item from the
seed, and never which annotator gave which: the first annotator is also the adjudicator, and
the order keeps their own label from always standing in one place.

Once the rulings are in, `settled_gold` reads the file as one label per item, which is what
`score` scores against (ADR 0010).
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from meaning_evals.agreement import LabelPair, paired_labels
from meaning_evals.errors import DataError
from meaning_evals.schema import GoldLabel, Item, ItemId, Mechanism, PassageId, Register

ADJUDICATOR = "adjudicated"
HALF = 0.5


@dataclass(frozen=True)
class SettledGold:
    """One label per item, by item id: `annotator`'s, but for the items ruled on."""

    labels: tuple[GoldLabel, ...]
    annotator: str
    rulings: int


def disagreements(
    items: Sequence[Item],
    registers: Mapping[PassageId, Register],
    gold: Sequence[GoldLabel],
    overlap_ids: frozenset[ItemId],
) -> list[LabelPair]:
    """The overlap items whose two labels differ in verdict or first mechanism, by item id.

    Labels are checked as `agreement` checks them, so a gold file that cannot give an
    agreement figure cannot be adjudicated either.
    """
    given = [label for label in gold if label.annotator != ADJUDICATOR]
    _, pairs = paired_labels(items, registers, given, overlap_ids)
    return [pair for pair in pairs if _verdict(pair.first) != _verdict(pair.second)]


def _verdict(label: GoldLabel) -> tuple[bool, Mechanism | None]:
    """What two labels must share to agree: the verdict and the first mechanism."""
    return label.diverges, label.mechanism


def _first_annotator(gold: Sequence[GoldLabel]) -> str:
    """Whose labels stand where nothing was ruled on: whoever labelled outside the overlap."""
    given = [label for label in gold if label.annotator != ADJUDICATOR]
    everyone = {label.annotator for label in given}
    outside = {label.annotator for label in given if not label.overlap}
    names = everyone if len(everyone) == 1 else outside
    if len(names) != 1:
        found = ", ".join(sorted(outside or everyone)) or "no annotator"
        raise DataError(f"cannot tell the first annotator from {found}")
    return next(iter(names))


def settled_gold(gold: Sequence[GoldLabel]) -> SettledGold:
    """Each item's one gold label: its ruling where there is one, else the first annotator's.

    Raises `DataError` where the file does not settle an item: the annotators disagree and
    nothing rules on it, the first annotator gave it no label, or one annotator gave it two.
    """
    if not gold:
        raise DataError("no gold labels; label the items and run import-gold")
    annotator = _first_annotator(gold)
    by_item: dict[ItemId, dict[str, GoldLabel]] = defaultdict(dict)
    problems = []
    for label in gold:
        if label.annotator in by_item[label.item_id]:
            problems.append(f"{label.item_id}: two gold labels by {label.annotator}")
        by_item[label.item_id][label.annotator] = label
    settled = []
    for item_id, labels in sorted(by_item.items()):
        if annotator not in labels:
            problems.append(f"{item_id}: no label by {annotator}")
        elif ADJUDICATOR not in labels and len({_verdict(g) for g in labels.values()}) > 1:
            problems.append(f"{item_id}: the annotators disagree and no ruling settles it")
        else:
            settled.append(labels.get(ADJUDICATOR, labels[annotator]))
    if problems:
        listed = "\n".join(f"- {problem}" for problem in problems)
        raise DataError(f"the gold labels are not settled: {len(problems)} problem(s):\n{listed}")
    rulings = sum(1 for label in settled if label.annotator == ADJUDICATOR)
    return SettledGold(tuple(settled), annotator, rulings)


def shown_order(pair: LabelPair, seed: int) -> tuple[GoldLabel, GoldLabel]:
    """The pair's two labels as A and B, in an order drawn for this item from `seed`."""
    # A seeded draw for presentation order, not for anything security-bearing.
    draw = random.Random(f"{seed}\x1f{pair.item.id}\x1fadjudication").random()  # noqa: S311
    return (pair.first, pair.second) if draw < HALF else (pair.second, pair.first)
