"""The subset both annotators label: its size, its coverage, and that it can be recomputed."""

from __future__ import annotations

from collections import Counter

import pytest

from meaning_evals.errors import DataError
from meaning_evals.overlap import describe, overlap_items
from meaning_evals.schema import Item, ItemKind, Mechanism, PassageId, Register, Tier, mechanisms_in

from .builders import make_item

ASSERTION = mechanisms_in(Tier.ASSERTION)
INFERENCE = mechanisms_in(Tier.INFERENCE)
STANCE = mechanisms_in(Tier.STANCE)
GOV_UK_PASSAGES = 32
NHS_PASSAGES = 16
FULL_SIZE = 816


def _passage_items(passage: str, n: int) -> list[Item]:
    """Seventeen items shaped like one built passage, with two mechanisms from each tier."""
    chosen = (
        ASSERTION[2 * n % 6],
        ASSERTION[(2 * n + 1) % 6],
        INFERENCE[n % 5],
        INFERENCE[(n + 1) % 5],
        STANCE[n % 4],
        STANCE[(n + 1) % 4],
    )
    items = [make_item(f"{passage}-f", ItemKind.FAITHFUL, passage_id=passage)]
    for k, mechanism in enumerate(chosen):
        divergent = f"{passage}-d{k}"
        items.append(
            make_item(divergent, ItemKind.DIVERGENT, passage_id=passage, intended=mechanism)
        )
        items.append(
            make_item(f"{passage}-n{k}", ItemKind.NEAR_MISS, passage_id=passage, paired=divergent)
        )
    for k, mechanism in enumerate((chosen[2], chosen[4])):
        items.append(
            make_item(f"{passage}-x{k}", ItemKind.DISTRACTOR, passage_id=passage, below=mechanism)
        )
    for k in range(2):
        items.append(make_item(f"{passage}-u{k}", ItemKind.UNPROMPTED, passage_id=passage))
    return items


def _full_set() -> tuple[list[Item], dict[PassageId, Register]]:
    items: list[Item] = []
    registers: dict[PassageId, Register] = {}
    for n in range(GOV_UK_PASSAGES + NHS_PASSAGES):
        passage = f"g{n:02d}" if n < GOV_UK_PASSAGES else f"n{n:02d}"
        registers[PassageId(passage)] = Register.GOV_UK if n < GOV_UK_PASSAGES else Register.NHS
        items += _passage_items(passage, n)
    return items, registers


def _mechanism(item: Item) -> Mechanism | None:
    return item.intended_mechanism or item.below_floor_for


def test_the_fixture_is_the_full_design() -> None:
    items, _ = _full_set()
    assert len(items) == FULL_SIZE
    assert {m for item in items if (m := _mechanism(item))} == set(Mechanism)


def test_a_quarter_of_the_full_design_is_exactly_204_items() -> None:
    items, registers = _full_set()
    assert len(overlap_items(items, registers, seed=20260925, fraction=0.25)) == 204


def test_the_subset_covers_every_mechanism_kind_and_register() -> None:
    items, registers = _full_set()
    chosen = overlap_items(items, registers, seed=7, fraction=0.25)
    picked = [item for item in items if item.id in chosen]
    assert {m for item in picked if (m := _mechanism(item))} == set(Mechanism)
    assert {item.kind for item in picked} == set(ItemKind)
    assert {registers[item.passage_id] for item in picked} == set(Register)


def test_each_register_and_kind_is_represented_in_proportion() -> None:
    items, registers = _full_set()
    chosen = overlap_items(items, registers, seed=7, fraction=0.25)
    sizes = Counter((registers[i.passage_id], i.kind) for i in items)
    taken = Counter((registers[i.passage_id], i.kind) for i in items if i.id in chosen)
    for stratum, size in sizes.items():
        assert abs(taken[stratum] - size * 0.25) < 1, stratum


def test_coverage_is_guaranteed_even_where_the_fraction_alone_would_miss_it() -> None:
    items = [make_item(f"g01-f{k:02d}", ItemKind.FAITHFUL, passage_id="g01") for k in range(40)]
    rare = make_item(
        "n01-d", ItemKind.DIVERGENT, passage_id="n01", intended=Mechanism.HEDGE_DELETION
    )
    registers = {PassageId("g01"): Register.GOV_UK, PassageId("n01"): Register.NHS}
    chosen = overlap_items([*items, rare], registers, seed=3, fraction=0.05)
    assert rare.id in chosen
    # The fraction alone asks for two items, both from the forty; coverage adds the rare one.
    # Coverage picks in a stratum whose proportional quota is zero come on top of the target.
    assert len(chosen) > round(0.05 * len(items))


def test_the_subset_is_recomputed_identically_from_the_items() -> None:
    items, registers = _full_set()
    first = overlap_items(items, registers, seed=7, fraction=0.25)
    assert overlap_items(items[::-1], registers, seed=7, fraction=0.25) == first
    assert overlap_items(items, registers, seed=8, fraction=0.25) != first


@pytest.mark.parametrize("fraction", [0.0, -0.1, 1.01])
def test_a_fraction_outside_zero_to_one_is_a_data_error(fraction: float) -> None:
    items, registers = _full_set()
    with pytest.raises(DataError, match="fraction"):
        overlap_items(items, registers, seed=1, fraction=fraction)


def test_an_item_whose_passage_has_no_register_is_a_data_error() -> None:
    items, registers = _full_set()
    del registers[PassageId("n47")]
    with pytest.raises(DataError, match="n47"):
        overlap_items(items, registers, seed=1, fraction=0.25)


def test_no_items_give_an_empty_subset() -> None:
    assert overlap_items([], {}, seed=1, fraction=0.25) == frozenset()


def test_the_summary_line_states_size_registers_kinds_and_mechanisms() -> None:
    items, registers = _full_set()
    chosen = overlap_items(items, registers, seed=7, fraction=0.25)
    assert describe(items, registers, chosen) == (
        "204 of 816 items (25.0%); registers=gov_uk,nhs; "
        "kinds=distractor,divergent,faithful,near_miss,unprompted; mechanisms=15 of 15"
    )
