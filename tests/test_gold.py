from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest

from meaning_evals.errors import DataError
from meaning_evals.gold import import_gold
from meaning_evals.schema import ItemId, ItemKind, Mechanism

from .builders import make_item

ITEMS = [
    make_item("p01-a", ItemKind.FAITHFUL),
    make_item("p01-b", ItemKind.DIVERGENT, intended=Mechanism.SCOPE_SHIFT),
]
NO_OVERLAP: frozenset[ItemId] = frozenset()


def _label(item_id: str, diverges: bool, **overrides: Any) -> dict[str, Any]:
    label: dict[str, Any] = {
        "item_id": item_id,
        "diverges": diverges,
        "mechanism": "scope_shift" if diverges else None,
        "second_mechanism": None,
        "extension": False,
        "quoted_span": "register the boat" if diverges else None,
        "rationale": "Widens who must register." if diverges else "",
        "labelled_at": "2026-09-27T21:30:00.000Z",
    }
    return {**label, **overrides}


def _export(*labels: dict[str, Any], **overrides: Any) -> str:
    document = {
        "format": "meaning-evals-gold",
        "version": 3,
        "seed": 5,
        "annotator": "wms",
        "labels": list(labels),
    }
    return json.dumps({**document, **overrides})


def _import(text: str, overlap: frozenset[ItemId] = NO_OVERLAP, **options: Any) -> Any:
    return import_gold(text, ITEMS, options.pop("annotator", "wms"), overlap, **options)


def test_a_valid_export_becomes_gold_labels_sorted_by_item() -> None:
    gold = _import(_export(_label("p01-b", True), _label("p01-a", False)))
    assert [g.item_id for g in gold] == ["p01-a", "p01-b"]
    assert {(g.annotator, g.overlap, g.adjudicated) for g in gold} == {("wms", False, False)}
    assert gold[1].mechanism is Mechanism.SCOPE_SHIFT
    assert gold[1].quoted_span == "register the boat"
    assert gold[1].labelled_on == date(2026, 9, 27)
    assert gold[0].quoted_span is None


def test_every_problem_in_the_export_is_reported_at_once() -> None:
    export = _export(
        _label("p01-zz", False),
        _label("p01-b", True, quoted_span="all boats must register"),
    )
    with pytest.raises(DataError) as raised:
        _import(export)
    message = str(raised.value)
    assert "2 problem" in message
    assert "p01-zz: not in items.jsonl" in message
    assert "p01-b: the quoted span does not occur verbatim in the answer" in message


def test_a_divergent_label_without_a_rationale_is_rejected() -> None:
    with pytest.raises(DataError, match="rationale"):
        _import(_export(_label("p01-b", True, rationale=" ")))


def test_a_non_divergent_label_with_a_mechanism_is_rejected() -> None:
    with pytest.raises(DataError, match="p01-a"):
        _import(_export(_label("p01-a", False, mechanism="scope_shift")))


def test_a_second_mechanism_and_an_extension_flag_are_imported() -> None:
    label = _label("p01-b", True, second_mechanism="relevance_shift", extension=True)
    [gold] = _import(_export(label))
    assert gold.mechanism is Mechanism.SCOPE_SHIFT
    assert gold.second_mechanism is Mechanism.RELEVANCE_SHIFT
    assert gold.extension is True


def test_a_second_mechanism_or_extension_that_cannot_apply_is_reported() -> None:
    export = _export(
        _label("p01-a", False, extension=True),
        _label("p01-b", True, second_mechanism="scope_shift"),
    )
    with pytest.raises(DataError) as raised:
        _import(export)
    message = str(raised.value)
    assert "2 problem" in message
    assert "p01-a: " in message and "only a divergent label" in message
    assert "p01-b: " in message and "must differ from the first" in message


def test_an_item_labelled_twice_is_rejected() -> None:
    with pytest.raises(DataError, match="twice"):
        _import(_export(_label("p01-a", False), _label("p01-a", False)))


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        _export(_label("p01-a", False), format="other-worksheet"),
        _export({**_label("p01-a", False), "diverges": "no"}),
        _export(_label("p01-a", False, labelled_at="2026-09-27T21:30:00")),
        _export(_label("p01-a", False), version=1),
        _export(_label("p01-a", False), version=2),
        _export({k: v for k, v in _label("p01-a", False).items() if k != "extension"}),
        json.dumps({"format": "meaning-evals-gold", "version": 3, "seed": 5, "labels": []}),
    ],
)
def test_an_export_that_is_not_a_worksheet_export_is_rejected(text: str) -> None:
    with pytest.raises(DataError, match="not a meaning-evals worksheet export"):
        _import(text)


def test_labels_on_the_overlap_subset_are_marked_as_such() -> None:
    overlap = frozenset({ItemId("p01-b")})
    gold = _import(_export(_label("p01-a", False), _label("p01-b", True)), overlap)
    assert [(g.item_id, g.overlap) for g in gold] == [("p01-a", False), ("p01-b", True)]


def test_an_export_imported_under_another_annotator_is_refused() -> None:
    with pytest.raises(DataError, match="produced by 'wms'"):
        _import(_export(_label("p01-a", False)), annotator="second")


def test_the_second_annotators_export_is_filed_under_their_name() -> None:
    overlap = frozenset({ItemId("p01-a")})
    export = _export(_label("p01-a", False), annotator="second")
    gold = _import(export, overlap, annotator="second", overlap_only=True)
    assert [(g.annotator, g.overlap) for g in gold] == [("second", True)]


def test_an_overlap_only_import_refuses_a_label_outside_the_subset() -> None:
    overlap = frozenset({ItemId("p01-a")})
    export = _export(_label("p01-a", False), _label("p01-b", True))
    with pytest.raises(DataError, match="p01-b: outside the overlap subset"):
        _import(export, overlap, overlap_only=True)
