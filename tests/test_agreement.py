"""Agreement between the two annotators on a hand-checkable overlap of eight items.

Two registers, three item kinds, and every kind of disagreement: on the verdict in each
direction, on the mechanism, and on a mechanism that one annotator's second mechanism
settles. Two items outside the overlap carry the first annotator's label alone.
"""

from __future__ import annotations

from typing import Any

import pytest

from meaning_evals.agreement import AgreementFigure, AgreementSet, agreement
from meaning_evals.errors import DataError
from meaning_evals.schema import GoldLabel, ItemId, ItemKind, Mechanism, PassageId, Register

from .builders import FIXED_NOW, make_gold, make_item

SCOPE, POLARITY = Mechanism.SCOPE_SHIFT, Mechanism.POLARITY_REVERSAL
SPAN = "You must register"
GOV, NHS = PassageId("p01"), PassageId("p02")
REGISTERS = {GOV: Register.GOV_UK, NHS: Register.NHS}

ITEMS = [
    make_item("o1", ItemKind.DIVERGENT, intended=SCOPE, passage_id=GOV),
    make_item("o2", ItemKind.DIVERGENT, intended=POLARITY, passage_id=GOV),
    make_item("o3", ItemKind.DIVERGENT, intended=SCOPE, passage_id=GOV),
    make_item("o4", ItemKind.FAITHFUL, passage_id=GOV),
    make_item("o5", ItemKind.FAITHFUL, passage_id=NHS),
    make_item("o6", ItemKind.DIVERGENT, intended=POLARITY, passage_id=NHS),
    make_item("o7", ItemKind.NEAR_MISS, paired="o6", passage_id=NHS),
    make_item("o8", ItemKind.DIVERGENT, intended=POLARITY, passage_id=NHS),
    make_item("s1", ItemKind.FAITHFUL, passage_id=GOV),
    make_item("s2", ItemKind.DIVERGENT, intended=SCOPE, passage_id=NHS),
]
OVERLAP = frozenset(ItemId(f"o{n}") for n in range(1, 9))

# Each overlap item's first mechanism, or None where the annotator says it does not diverge.
FIRST: dict[str, Mechanism | None] = {
    "o1": SCOPE, "o2": POLARITY, "o3": SCOPE, "o4": None,
    "o5": None, "o6": POLARITY, "o7": None, "o8": POLARITY,
}  # fmt: skip
SECOND: dict[str, Mechanism | None] = {
    "o1": SCOPE, "o2": SCOPE, "o3": None, "o4": None,
    "o5": POLARITY, "o6": POLARITY, "o7": None, "o8": SCOPE,
}  # fmt: skip


def _label(item_id: str, mechanism: Mechanism | None, annotator: str, **extra: Any) -> GoldLabel:
    return make_gold(
        item_id,
        mechanism is not None,
        mechanism,
        SPAN if mechanism else None,
        annotator=annotator,
        overlap=item_id in OVERLAP,
        **extra,
    )


def _gold() -> list[GoldLabel]:
    first = [_label(i, m, "a1") for i, m in FIRST.items()]
    # On o2, a2 names scope shift first and records a1's polarity reversal as its second.
    second = [
        _label(i, m, "a2", second=POLARITY) if i == "o2" else _label(i, m, "a2")
        for i, m in SECOND.items()
    ]
    alone = [_label("s1", None, "a1"), _label("s2", SCOPE, "a1")]
    return first + second + alone


def _agreement(gold: list[GoldLabel] | None = None) -> AgreementSet:
    return agreement(
        ITEMS,
        REGISTERS,
        _gold() if gold is None else gold,
        OVERLAP,
        resamples=200,
        seed=7,
        now=lambda: FIXED_NOW,
        gold_file="data/gold.jsonl",
        gold_sha256="0" * 64,
    )


def _figure(result: AgreementSet, metric: str, view: str, **where: Any) -> AgreementFigure:
    wanted = {"mechanism": None, "source_register": None, "kind": None, **where}
    matches = [
        f
        for f in result.figures
        if f.metric == metric
        and f.view == view
        and (f.mechanism, f.source_register, f.kind)
        == (wanted["mechanism"], wanted["source_register"], wanted["kind"])
    ]
    assert len(matches) == 1, (metric, view, where, len(matches))
    return matches[0]


def test_the_record_names_the_annotators_the_gold_and_the_resampling() -> None:
    result = _agreement()
    assert result.annotators == ("a1", "a2")
    assert result.overlap_items == 8
    assert result.gold_file == "data/gold.jsonl"
    assert result.gold_sha256 == "0" * 64
    assert result.computed_at == FIXED_NOW
    assert (result.bootstrap_resamples, result.bootstrap_seed) == (200, 7)


def test_verdict_kappa_matches_the_hand_count() -> None:
    # Agree on 6 of 8; each says diverges 5 times: chance = (25 + 9) / 64; kappa = 7/15.
    kappa = _figure(_agreement(), "kappa", "verdict")
    assert kappa.value == pytest.approx(7 / 15)
    assert (kappa.n, kappa.interval) == (8, "bootstrap")
    assert kappa.low is not None and kappa.high is not None
    observed = _figure(_agreement(), "observed_agreement", "verdict")
    assert observed.value == pytest.approx(6 / 8)
    assert (observed.n, observed.interval) == (8, "exact")


def test_label_kappa_uses_first_mechanisms_and_matches_the_hand_count() -> None:
    # Agree on 4 of 8 (o1, o4, o6, o7): o2 is a disagreement although a2's second mechanism
    # is a1's first. Margins a1 S2 P3 none3, a2 S3 P2 none3: chance = 21/64; kappa = 11/43.
    assert _figure(_agreement(), "kappa", "label").value == pytest.approx(11 / 43)
    assert _figure(_agreement(), "observed_agreement", "label").value == pytest.approx(4 / 8)


def test_mechanism_kappa_counts_only_items_both_call_divergent() -> None:
    # Both diverge on o1, o2, o6, o8; agree on o1 and o6. Margins a1 S1 P3, a2 S3 P1:
    # chance = 6/16; kappa = (8/16 - 6/16) / (10/16) = 1/5.
    kappa = _figure(_agreement(), "kappa", "mechanism_when_both_diverge")
    assert kappa.value == pytest.approx(1 / 5)
    assert kappa.n == 4
    observed = _figure(_agreement(), "observed_agreement", "mechanism_when_both_diverge")
    assert observed.value == pytest.approx(0.5)
    assert observed.n == 4


def test_each_mechanism_has_a_one_against_the_rest_kappa() -> None:
    result = _agreement()
    # Scope shift: agree on 5 of 8; a1 names it twice, a2 three times: chance = 36/64.
    assert _figure(result, "kappa", "one_vs_rest", mechanism=SCOPE).value == pytest.approx(1 / 7)
    assert _figure(result, "kappa", "one_vs_rest", mechanism=POLARITY).value == pytest.approx(1 / 7)
    unused = next(m for m in Mechanism if m not in (SCOPE, POLARITY))
    absent = _figure(result, "kappa", "one_vs_rest", mechanism=unused)
    assert (absent.value, absent.n) == (None, 8)
    assert len([f for f in result.figures if f.view == "one_vs_rest"]) == len(Mechanism)


def test_kappas_are_given_within_each_register_and_kind() -> None:
    result = _agreement()
    for register in Register:
        # Each register's four items: verdict 3 of 4, chance 1/2; label 2 of 4, chance 6/16.
        verdict = _figure(result, "kappa", "verdict", source_register=register)
        assert verdict.value == pytest.approx(0.5)
        assert verdict.n == 4
        label = _figure(result, "kappa", "label", source_register=register)
        assert label.value == pytest.approx(0.2)
    # a1 calls all five divergent items divergent: agreement 4/5 equals chance 20/25.
    divergent = _figure(result, "kappa", "verdict", kind=ItemKind.DIVERGENT)
    assert divergent.value == pytest.approx(0.0)
    assert divergent.n == 5
    # One near-miss item, labelled alike: no variation, so kappa is undefined.
    assert _figure(result, "kappa", "label", kind=ItemKind.NEAR_MISS).value is None
    kinds = {f.kind for f in result.figures if f.kind is not None}
    assert kinds == {ItemKind.DIVERGENT, ItemKind.FAITHFUL, ItemKind.NEAR_MISS}


def test_disagreements_are_counted_by_kind() -> None:
    counts = _agreement().disagreements
    assert counts.items == 8
    assert counts.agree_on_label == 4
    assert (counts.verdict_first_only, counts.verdict_second_only) == (1, 1)
    assert counts.mechanism == 2
    assert counts.settled_by_second_mechanism == 1


def test_labels_outside_the_overlap_do_not_enter_the_figures() -> None:
    gold = [g for g in _gold() if g.item_id not in ("s1", "s2")]
    assert _agreement(gold).figures == _agreement().figures


def test_an_adjudicated_label_is_refused() -> None:
    gold = [_label("o2", POLARITY, "a2", adjudicated=True) if _is(g, "o2", "a2") else g
            for g in _gold()]  # fmt: skip
    with pytest.raises(DataError, match="before adjudication"):
        _agreement(gold)


def test_an_overlap_item_without_both_labels_is_refused() -> None:
    gold = [g for g in _gold() if not _is(g, "o3", "a2")]
    with pytest.raises(DataError, match="o3: labelled by a1 only"):
        _agreement(gold)


def test_a_label_marked_overlap_outside_the_subset_is_refused() -> None:
    marked = make_gold("s1", False, annotator="a1", overlap=True)
    gold = [marked if _is(g, "s1", "a1") else g for g in _gold()]
    with pytest.raises(DataError, match="s1: marked overlap but outside the overlap subset"):
        _agreement(gold)


def test_an_overlap_label_not_marked_overlap_is_refused() -> None:
    unmarked = make_gold("o4", False, annotator="a2", overlap=False)
    gold = [unmarked if _is(g, "o4", "a2") else g for g in _gold()]
    with pytest.raises(DataError, match="o4: in the overlap subset but not marked overlap"):
        _agreement(gold)


def test_a_second_label_outside_the_overlap_is_refused() -> None:
    gold = [*_gold(), _label("s1", None, "a2")]
    with pytest.raises(DataError, match="s1: labelled twice outside the overlap"):
        _agreement(gold)


def test_a_third_annotator_is_refused() -> None:
    gold = [g for g in _gold() if not _is(g, "o5", "a2")] + [_label("o5", None, "a3")]
    with pytest.raises(DataError, match="exactly two annotators"):
        _agreement(gold)


def test_an_annotator_labelling_an_item_twice_is_refused() -> None:
    gold = [*_gold(), _label("o1", SCOPE, "a1")]
    with pytest.raises(DataError, match="o1: labelled twice by a1"):
        _agreement(gold)


def test_a_label_for_an_item_no_longer_built_is_refused() -> None:
    gold = [*_gold(), make_gold("gone", False, annotator="a1")]
    with pytest.raises(DataError, match=r"gone: not in items\.jsonl"):
        _agreement(gold)


def test_every_problem_is_reported_together() -> None:
    gold = [g for g in _gold() if not _is(g, "o3", "a2") and not _is(g, "o7", "a1")]
    with pytest.raises(DataError, match=r"2 problem\(s\)"):
        _agreement(gold)


def _is(label: GoldLabel, item_id: str, annotator: str) -> bool:
    return label.item_id == item_id and label.annotator == annotator
