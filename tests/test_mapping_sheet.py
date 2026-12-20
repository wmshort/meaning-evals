"""The expert's blind mapping sheet: what its page gives away, and what its import accepts."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from meaning_evals.errors import DataError
from meaning_evals.mapping import Description, descriptions
from meaning_evals.mapping_sheet import card_name, import_mappings, mapping_payload
from meaning_evals.schema import MECHANISM_TEXT, DescriptionMapping, JudgeArm, Mechanism
from meaning_evals.worksheet import render_page

from .builders import FIXED_NOW, make_result

SEED = 11


def _sample(n: int = 4) -> list[Description]:
    return descriptions(
        make_result(
            f"p0{i}-item",
            f"judge-{i}",
            1 + i % 2,
            True,
            arm=JudgeArm.OPEN,
            description=f"Description {i} </script><b>",
            span=f"words {i}",
        )
        for i in range(n)
    )


def _page(sample: list[Description], annotator: str = "a1") -> str:
    return render_page("mapping.html", mapping_payload(sample, SEED, annotator))


def _data(page: str) -> Any:
    found = re.search(
        r'<script id="worksheet-data" type="application/json">(.*?)</script>', page, re.S
    )
    assert found is not None
    return json.loads(found.group(1))


def _export(sample: list[Description], **update: Any) -> str:
    """What the page exports once every card is mapped: the first as none, the rest by position."""
    choices = ["none", *(mechanism.value for mechanism in Mechanism)]
    document = {
        "format": "meaning-evals-mapping",
        "version": 1,
        "seed": SEED,
        "annotator": "a1",
        "mappings": [
            {"id": card_name(d, SEED), "choice": c, "mapped_at": "2026-12-20T10:00:00.000Z"}
            for d, c in zip(sample, choices, strict=False)
        ],
    }
    return json.dumps(document | update)


def _import(
    text: str, sample: list[Description], annotator: str = "a1"
) -> list[DescriptionMapping]:
    return import_mappings(text, sample, SEED, annotator)


def test_the_page_shows_each_description_and_quotation_and_nothing_of_its_source() -> None:
    sample = _sample()
    page = _page(sample)
    data = _data(page)
    assert {(c["description"], c["quoted"]) for c in data["cards"]} == {
        (d.text, d.quoted) for d in sample
    }
    assert {key for card in data["cards"] for key in card} == {"id", "description", "quoted"}
    for told in [d.item_id for d in sample] + [str(d.judge) for d in sample]:
        assert told not in page


def test_the_page_offers_every_mechanism_with_its_definition_question_and_threshold() -> None:
    shown = {
        m["id"]: (m["label"], m["definition"], m["diagnostic"], m["floor"])
        for m in _data(_page(_sample()))["mechanisms"]
    }
    assert shown == {
        m.value: (t.label, t.definition, t.diagnostic, t.floor) for m, t in MECHANISM_TEXT.items()
    }


def test_two_annotators_meet_the_cards_in_different_orders_and_one_always_in_the_same() -> None:
    sample = _sample(9)
    first, again, other = (
        [card["id"] for card in _data(_page(order, who))["cards"]]
        for order, who in ((sample, "a1"), (sample[::-1], "a1"), (sample, "a2"))
    )
    assert first == again
    assert first != other
    assert sorted(first) == sorted(other)


def test_a_card_name_changes_with_every_part_of_its_source() -> None:
    sample = _sample(2)
    one = sample[0]
    others = [
        Description(sample[1].item_id, one.judge, one.run, one.text, one.quoted),
        Description(one.item_id, "judge-9", one.run, one.text, one.quoted),
        Description(one.item_id, one.judge, 2, one.text, one.quoted),
    ]
    assert len({card_name(d, SEED) for d in (one, *others)} | {card_name(one, 12)}) == 5


def test_an_empty_sample_or_annotator_makes_no_sheet() -> None:
    with pytest.raises(DataError, match="no descriptions to map"):
        mapping_payload([], SEED, "a1")
    with pytest.raises(DataError, match="annotator name"):
        mapping_payload(_sample(), SEED, " ")


def test_an_export_becomes_one_mapping_for_each_description_under_the_annotators_name() -> None:
    sample = _sample()
    imported = _import(_export(sample), sample)
    first, second, third, *_ = Mechanism
    assert [(m.item_id, m.judge, m.run, m.choice) for m in imported] == [
        ("p00-item", "judge-0", 1, "none"),
        ("p01-item", "judge-1", 2, first),
        ("p02-item", "judge-2", 1, second),
        ("p03-item", "judge-3", 2, third),
    ]
    assert {(m.rater, m.raw, m.returned_model_id) for m in imported} == {("a1", None, None)}
    assert imported[0].mapped_at > FIXED_NOW


def test_every_problem_in_an_export_is_reported_at_once() -> None:
    sample = _sample()
    mappings = json.loads(_export(sample))["mappings"]
    wrong = [mappings[0], mappings[0], {**mappings[1], "id": "stranger"}]
    with pytest.raises(DataError) as caught:
        _import(_export(sample, mappings=wrong), sample)
    message = str(caught.value)
    assert "3 problem(s)" in message
    assert f"{mappings[0]['id']}: mapped twice" in message
    assert "stranger: not in the sample" in message
    assert "3 of 4 not mapped" in message


@pytest.mark.parametrize(
    ("update", "message"),
    [
        ({"annotator": "a2"}, "produced by 'a2'"),
        ({"seed": 12}, "drawn with seed 12, not 11"),
        ({"format": "meaning-evals-gold"}, "not a mapping sheet's export"),
        ({"version": 2}, "not a mapping sheet's export"),
    ],
)
def test_an_export_from_another_sheet_is_refused(update: dict[str, Any], message: str) -> None:
    sample = _sample()
    with pytest.raises(DataError, match=message):
        _import(_export(sample, **update), sample)
