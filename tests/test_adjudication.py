"""Adjudication on the agreement fixture: the four items whose labels differ, shown
unattributed as A and B, and ruled on by a third label filed beside the two."""

from __future__ import annotations

import json

import pytest

from meaning_evals.adjudication import ADJUDICATOR, disagreements, settled_gold, shown_order
from meaning_evals.agreement import LabelPair
from meaning_evals.errors import DataError
from meaning_evals.gold import import_gold
from meaning_evals.schema import GoldLabel, ItemId, Register
from meaning_evals.worksheet import render_worksheet, worksheet_payload

from .builders import make_gold, make_passage
from .test_agreement import ITEMS, OVERLAP, POLARITY, REGISTERS, SCOPE, SPAN, _gold
from .test_worksheet import _embedded, assert_blind

DISAGREED = ["o2", "o3", "o5", "o8"]
TO_RULE = frozenset(ItemId(i) for i in DISAGREED)
PASSAGES = [make_passage("p01"), make_passage("p02", Register.NHS)]
SHOWN_LABEL_FIELDS = {
    "diverges",
    "mechanism",
    "second_mechanism",
    "extension",
    "quoted_span",
    "rationale",
}


def _pairs(gold: list[GoldLabel] | None = None) -> list[LabelPair]:
    return disagreements(ITEMS, REGISTERS, _gold() if gold is None else gold, OVERLAP)


def _sheet(gold: list[GoldLabel] | None = None) -> str:
    pairs = _pairs(gold)
    candidates = {pair.item.id: shown_order(pair, 7) for pair in pairs}
    shown = [pair.item for pair in pairs]
    return render_worksheet(worksheet_payload(PASSAGES, shown, 7, ADJUDICATOR, candidates))


def _rulings(item_ids: list[str], annotator: str = ADJUDICATOR) -> str:
    labels = [
        {
            "item_id": item_id,
            "diverges": False,
            "mechanism": None,
            "second_mechanism": None,
            "extension": False,
            "quoted_span": None,
            "rationale": "Ruled on reading both labels against the guidance.",
            "labelled_at": "2026-12-15T10:00:00.000Z",
        }
        for item_id in item_ids
    ]
    document = {"format": "meaning-evals-gold", "version": 3, "seed": 7, "annotator": annotator}
    return json.dumps({**document, "labels": labels})


def test_the_items_to_adjudicate_are_those_whose_labels_differ() -> None:
    # o2 and o8 differ on the mechanism, o3 and o5 on the verdict; o2's second label names
    # the first label's mechanism as its second, and is a disagreement all the same.
    assert [pair.item.id for pair in _pairs()] == DISAGREED


def test_rulings_already_imported_leave_the_items_unchanged() -> None:
    ruling = make_gold(
        "o2", True, POLARITY, SPAN, annotator=ADJUDICATOR, overlap=True, adjudicated=True
    )
    assert [pair.item.id for pair in _pairs([*_gold(), ruling])] == DISAGREED


def test_labels_filed_wrongly_are_refused_as_agreement_refuses_them() -> None:
    gold = [g for g in _gold() if not (g.item_id == "o3" and g.annotator == "a2")]
    with pytest.raises(DataError, match="o3: labelled by a1 only"):
        _pairs(gold)


def test_the_order_of_a_and_b_is_drawn_per_item_from_the_seed() -> None:
    pair = _pairs()[0]
    assert shown_order(pair, 7) == shown_order(pair, 7)
    assert set(shown_order(pair, 7)) == {pair.first, pair.second}
    assert {shown_order(pair, seed)[0].annotator for seed in range(20)} == {"a1", "a2"}


def test_the_sheet_shows_both_labels_and_never_who_gave_them() -> None:
    names = {"a1": "wilhelmina", "a2": "zebedee"}
    renamed = [g.model_copy(update={"annotator": names[g.annotator]}) for g in _gold()]
    html = _sheet(renamed)
    assert "wilhelmina" not in html and "zebedee" not in html
    data = _embedded(html)
    assert data["annotator"] == ADJUDICATOR
    assert [record["id"] for record in sorted(data["items"], key=lambda r: r["id"])] == DISAGREED
    assert sorted(data["candidates"]) == DISAGREED
    shown = [label for pair in data["candidates"].values() for label in pair]
    assert len(shown) == 2 * len(DISAGREED)
    assert all(set(label) == SHOWN_LABEL_FIELDS for label in shown)
    assert_blind(html, ITEMS)


def test_each_candidate_carries_the_label_as_it_was_given() -> None:
    o3 = _embedded(_sheet())["candidates"]["o3"]
    assert {(c["diverges"], c["mechanism"], c["quoted_span"]) for c in o3} == {
        (True, "scope_shift", SPAN),
        (False, None, None),
    }


def test_a_candidate_for_an_item_not_on_the_sheet_is_refused() -> None:
    pair = _pairs()[0]
    with pytest.raises(DataError, match="o2: not on the sheet"):
        worksheet_payload(
            PASSAGES, [ITEMS[0]], 7, ADJUDICATOR, {pair.item.id: shown_order(pair, 7)}
        )


def test_an_ordinary_worksheet_carries_no_candidates() -> None:
    assert (
        _embedded(render_worksheet(worksheet_payload(PASSAGES, ITEMS, 7, "a1")))["candidates"] == {}
    )


def test_the_page_offers_each_label_as_a_start_and_asks_a_reason_for_every_ruling() -> None:
    html = _sheet()
    assert '"Start from " + letter' in html
    is_done = html.split("function isDone(item)", 1)[1].split("function touch", 1)[0]
    assert "ADJUDICATING" in is_done
    assert "meaning-evals-adjudication.json" in html


def test_rulings_are_imported_as_adjudicated_labels_on_the_overlap() -> None:
    gold = import_gold(_rulings(DISAGREED), ITEMS, ADJUDICATOR, OVERLAP, adjudicating=TO_RULE)
    assert {(g.item_id, g.annotator, g.overlap, g.adjudicated) for g in gold} == {
        (item_id, ADJUDICATOR, True, True) for item_id in DISAGREED
    }


def test_a_missing_ruling_is_refused() -> None:
    with pytest.raises(DataError, match="o8: no ruling"):
        import_gold(_rulings(DISAGREED[:3]), ITEMS, ADJUDICATOR, OVERLAP, adjudicating=TO_RULE)


def test_a_ruling_on_an_item_the_annotators_agree_on_is_refused() -> None:
    text = _rulings([*DISAGREED, "o1"])
    with pytest.raises(DataError, match="o1: not among the items to adjudicate"):
        import_gold(text, ITEMS, ADJUDICATOR, OVERLAP, adjudicating=TO_RULE)


def test_rulings_are_filed_only_under_the_adjudicator() -> None:
    with pytest.raises(DataError, match="rulings are filed under 'adjudicated'"):
        import_gold(_rulings(DISAGREED, "a1"), ITEMS, "a1", OVERLAP, adjudicating=TO_RULE)
    with pytest.raises(DataError, match="only rulings are filed under 'adjudicated'"):
        import_gold(_rulings(DISAGREED), ITEMS, ADJUDICATOR, OVERLAP)


RULED = {"o2": POLARITY, "o3": None, "o5": None, "o8": SCOPE}


def _ruled_gold() -> list[GoldLabel]:
    """The fixture's labels with a ruling on each of its four disagreements."""
    rulings = [
        make_gold(
            item_id,
            mechanism is not None,
            mechanism,
            SPAN if mechanism else None,
            annotator=ADJUDICATOR,
            overlap=True,
            adjudicated=True,
        )
        for item_id, mechanism in RULED.items()
    ]
    return _gold() + rulings


def test_the_settled_gold_is_the_ruling_where_there_is_one_and_the_first_annotators_elsewhere() -> (
    None
):
    settled = settled_gold(_ruled_gold())
    labels = {label.item_id: label for label in settled.labels}
    assert len(settled.labels) == len(labels) == len(ITEMS)
    assert {i for i, label in labels.items() if label.annotator == ADJUDICATOR} == set(RULED)
    assert {i: labels[ItemId(i)].mechanism for i in RULED} == RULED
    # a1 alone labelled s1 and s2, outside the overlap, which is what makes a1 the first.
    assert {labels[ItemId(i)].annotator for i in ("o1", "o4", "o6", "o7", "s1", "s2")} == {"a1"}
    assert (settled.annotator, settled.rulings) == ("a1", 4)


def test_the_first_annotator_is_the_one_who_labelled_outside_the_overlap_whatever_their_name() -> (
    None
):
    names = {"a1": "zoe", "a2": "adam"}
    renamed = [
        label.model_copy(update={"annotator": names.get(label.annotator, label.annotator)})
        for label in _ruled_gold()
    ]
    assert settled_gold(renamed).annotator == "zoe"


def test_a_single_annotators_labels_are_their_own_settled_gold() -> None:
    alone = [label for label in _gold() if label.annotator == "a1"]
    settled = settled_gold(alone)
    assert (list(settled.labels), settled.annotator, settled.rulings) == (
        sorted(alone, key=lambda label: label.item_id),
        "a1",
        0,
    )


def test_a_disagreement_without_a_ruling_is_not_settled() -> None:
    missing = [g for g in _ruled_gold() if (g.item_id, g.annotator) != ("o5", ADJUDICATOR)]
    with pytest.raises(DataError, match="o5: the annotators disagree and no ruling settles it"):
        settled_gold(missing)


def test_an_item_only_the_second_annotator_labelled_is_not_settled() -> None:
    missing = [g for g in _ruled_gold() if (g.item_id, g.annotator) != ("o1", "a1")]
    with pytest.raises(DataError, match="o1: no label by a1"):
        settled_gold(missing)


def test_an_item_one_annotator_labelled_twice_is_not_settled() -> None:
    with pytest.raises(DataError, match="o1: two gold labels by a1"):
        settled_gold([*_ruled_gold(), _gold()[0]])


def test_labels_from_which_no_first_annotator_can_be_told_are_not_settled() -> None:
    overlap_only = [label for label in _ruled_gold() if label.overlap]
    with pytest.raises(DataError, match="cannot tell the first annotator from a1, a2"):
        settled_gold(overlap_only)


def test_no_labels_are_not_settled() -> None:
    with pytest.raises(DataError, match="no gold labels"):
        settled_gold([])
