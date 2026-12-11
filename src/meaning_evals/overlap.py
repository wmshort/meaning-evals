"""Which items both annotators label, chosen once and recomputable from the data.

Double-labelling eight hundred items is roughly twenty hours per annotator. Reliability does
not need it: a stratified subset labelled by both, with the remainder labelled once, gives a
defensible figure at a quarter of the cost. This module decides that subset.

The choice is a pure function of the item set, the seed and the fraction. Nothing is stored,
so nothing can drift out of step with the data, and the worksheet writer and the label
importer arrive at the same subset without passing a file between them. Rebuild a passage
and its items get new ids, so the subset changes with them — which is correct, since the old
items no longer exist.

Selection runs in two passes.

**Coverage.** Every mechanism in use, every item kind and every register must appear at
least once, or the agreement figure says nothing about whichever is missing. These are
guaranteed first.

**Proportional fill.** The rest is allocated across register-by-kind strata in proportion to
their size, by largest remainder, so the subset mirrors the item set and comes to the
requested size rather than drifting above it. An earlier version guaranteed one item per
register-by-kind-by-mechanism stratum, which sounds stronger but is not: with thin strata it
forced the subset to well over half the set, which is the cost the partial design exists to
avoid.

The subset is never shown to an annotator. The first annotator labels everything and cannot
tell which of their labels will be compared; the second receives only the subset and has
nothing to compare it against.
"""

from __future__ import annotations

import random
from collections.abc import Sequence

from meaning_evals.errors import DataError
from meaning_evals.schema import Item, ItemId, ItemKind, Mechanism, PassageId, Register

Stratum = tuple[Register, ItemKind]


def _mechanism_of(item: Item) -> Mechanism | None:
    """The mechanism an item carries itself: the one it was built on, or the floor it sits under.

    A near-miss twin is deliberately not counted as carrying its partner's mechanism. Covering
    a mechanism through its twin alone would mean the agreement figure for that mechanism
    rested on an item that does not exhibit it — the negative case without the positive one.
    Twins still enter the subset through the proportional fill.
    """
    return item.intended_mechanism or item.below_floor_for


def _quotas(strata: dict[Stratum, list[Item]], target: int) -> dict[Stratum, int]:
    """Largest-remainder allocation of `target` places across strata, by size."""
    total = sum(len(members) for members in strata.values())
    exact = {key: len(members) * target / total for key, members in strata.items()}
    quota = {key: min(int(share), len(strata[key])) for key, share in exact.items()}
    remaining = target - sum(quota.values())
    order = sorted(
        strata,
        key=lambda key: (-(exact[key] - int(exact[key])), key[0].value, key[1].value),
    )
    for key in order:
        if remaining <= 0:
            break
        if quota[key] < len(strata[key]):
            quota[key] += 1
            remaining -= 1
    return quota


def overlap_items(
    items: Sequence[Item],
    registers: dict[PassageId, Register],
    seed: int,
    fraction: float,
) -> frozenset[ItemId]:
    """The item ids both annotators label.

    `registers` maps passage id to register. The result holds `round(fraction * len(items))`
    items, or more only when coverage of a mechanism, kind or register demands it.
    """
    if not 0.0 < fraction <= 1.0:
        raise DataError(f"overlap fraction must be above 0 and at most 1; got {fraction}")
    if not items:
        return frozenset()
    if absent := sorted({item.passage_id for item in items} - registers.keys()):
        raise DataError(f"items refer to passage(s) with no register: {', '.join(absent)}")

    target = max(1, round(len(items) * fraction))

    ordered = sorted(items, key=lambda item: item.id)
    random.Random(seed).shuffle(ordered)  # noqa: S311 - reproducible, not a secret

    chosen: dict[ItemId, Item] = {}
    wanted_mechanisms = {m for item in items if (m := _mechanism_of(item)) is not None}
    wanted_kinds = {item.kind for item in items}
    wanted_registers = {registers[item.passage_id] for item in items}
    for item in ordered:
        mechanism = _mechanism_of(item)
        register = registers[item.passage_id]
        if (
            (mechanism is not None and mechanism in wanted_mechanisms)
            or item.kind in wanted_kinds
            or register in wanted_registers
        ):
            chosen[item.id] = item
            if mechanism is not None:
                wanted_mechanisms.discard(mechanism)
            wanted_kinds.discard(item.kind)
            wanted_registers.discard(register)
        if not (wanted_mechanisms or wanted_kinds or wanted_registers):
            break

    strata: dict[Stratum, list[Item]] = {}
    for item in ordered:
        strata.setdefault((registers[item.passage_id], item.kind), []).append(item)
    quota = _quotas(strata, target)
    for key, members in strata.items():
        taken = sum(1 for item in members if item.id in chosen)
        for item in members:
            if taken >= quota[key]:
                break
            if item.id not in chosen:
                chosen[item.id] = item
                taken += 1
    return frozenset(chosen)


def describe(
    items: Sequence[Item], registers: dict[PassageId, Register], chosen: frozenset[ItemId]
) -> str:
    """A one-line summary of what the subset covers, for the run log and the paper."""
    picked = [item for item in items if item.id in chosen]
    kinds = sorted({item.kind.value for item in picked})
    mechanisms = {m for item in picked if (m := _mechanism_of(item)) is not None}
    regs = sorted({registers[item.passage_id].value for item in picked})
    share = len(picked) / len(items) if items else 0.0
    return (
        f"{len(picked)} of {len(items)} items ({share:.1%}); "
        f"registers={','.join(regs)}; kinds={','.join(kinds)}; "
        f"mechanisms={len(mechanisms)} of {len(Mechanism)}"
    )
