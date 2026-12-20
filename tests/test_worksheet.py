from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from meaning_evals.errors import DataError
from meaning_evals.gold import ExportedLabel, WorksheetExport
from meaning_evals.prompts import TIER_HEADING
from meaning_evals.schema import MECHANISM_TEXT, Item, ItemId, ItemKind, Mechanism, Tier
from meaning_evals.worksheet import render_worksheet, worksheet_payload, write_worksheet

from .builders import FAITHFUL_ANSWER, PASSAGE_TEXT, make_item, make_passage

MECHANISMS = list(Mechanism)
SHOWN_FIELDS = {"id", "passage_id", "question", "answer"}
HIDDEN_WORDS = (
    "intended_mechanism",
    "paired_item",
    "below_floor_for",
    "near_miss",
    "faithful",
    "divergent",
    "distractor",
    "unprompted",
    "overlap",
    "requested_model",
    "returned_model",
    "source_register",
)


def _items() -> list[Item]:
    items = [make_item("p01-f", ItemKind.FAITHFUL)]
    for i, mechanism in enumerate(MECHANISMS[:4]):
        items.append(
            make_item(
                f"p01-d{i}",
                ItemKind.DIVERGENT,
                intended=mechanism,
                answer=FAITHFUL_ANSWER.replace("40", str(50 + i)),
            )
        )
        items.append(make_item(f"p01-n{i}", ItemKind.NEAR_MISS, paired=f"p01-d{i}"))
    items.append(make_item("p01-x", ItemKind.DISTRACTOR, below=Mechanism.PATHOS_INJECTION))
    items.append(make_item("p01-u", ItemKind.UNPROMPTED))
    return items


def _payload(items: list[Item], seed: int = 5, annotator: str = "wms") -> Any:
    return worksheet_payload([make_passage()], items, seed=seed, annotator=annotator)


def _embedded(html: str) -> dict[str, Any]:
    found = re.search(
        r'<script id="worksheet-data" type="application/json">(.*?)</script>', html, re.S
    )
    assert found is not None
    data: dict[str, Any] = json.loads(found.group(1))
    return data


def assert_blind(html: str, items: list[Item]) -> None:
    """The worksheet shows passage, question and answer only: no generation intent."""
    for word in HIDDEN_WORDS:
        assert word not in html, f"{word!r} appears in the worksheet"
    shown = _embedded(html)["items"]
    assert all(set(record) == SHOWN_FIELDS for record in shown)
    by_id = {item.id: item for item in items}
    for record in shown:
        item = by_id[record["id"]]
        for mechanism in (item.intended_mechanism, item.below_floor_for):
            if mechanism is not None:
                assert mechanism.value not in json.dumps(record)


def test_worksheet_hides_every_trace_of_generation_intent() -> None:
    items = _items()
    html = render_worksheet(_payload(items))
    assert_blind(html, items)
    assert FAITHFUL_ANSWER in json.dumps(_embedded(html), ensure_ascii=False)


def test_the_blindness_check_catches_a_leaked_intended_mechanism() -> None:
    items = _items()
    html = render_worksheet(_payload(items))
    leaked = html.replace('"passage_id":', '"note":"scope_shift","passage_id":')
    with pytest.raises(AssertionError):
        assert_blind(leaked, items)
    named = html.replace('"passage_id":', '"intended_mechanism":"x","passage_id":', 1)
    with pytest.raises(AssertionError):
        assert_blind(named, items)


def test_items_are_shuffled_with_a_fixed_seed() -> None:
    items = _items()
    order = [r.id for r in _payload(items).items]
    again = [r.id for r in _payload(items[::-1]).items]
    other = [r.id for r in _payload(items, seed=6).items]
    assert order == again
    assert order != other
    assert sorted(order) == sorted(item.id for item in items)
    assert order != sorted(order)


def test_payload_carries_the_passage_once_and_every_mechanism_to_choose_from() -> None:
    payload = _payload(_items()).model_dump(mode="json")
    assert payload["passages"] == {"p01": {"title": "Invented fixture page", "text": PASSAGE_TEXT}}
    assert [m["id"] for m in payload["mechanisms"]] == [m.value for m in Mechanism]
    assert payload["mechanisms"][0] == {
        "id": "deontic_reversal",
        "label": MECHANISM_TEXT[Mechanism.DEONTIC_REVERSAL].label,
        "tier": "assertion",
        "definition": MECHANISM_TEXT[Mechanism.DEONTIC_REVERSAL].definition,
        "diagnostic": MECHANISM_TEXT[Mechanism.DEONTIC_REVERSAL].diagnostic,
        "floor": MECHANISM_TEXT[Mechanism.DEONTIC_REVERSAL].floor,
    }
    assert (payload["format"], payload["version"], payload["annotator"]) == (
        "meaning-evals-gold",
        3,
        "wms",
    )


def test_text_that_could_close_the_script_tag_is_escaped() -> None:
    hostile = make_item(
        "p01-x", ItemKind.FAITHFUL, answer="Fine </script><script>alert(1)</script>"
    )
    html = render_worksheet(_payload([hostile], seed=1))
    assert "<script>alert(1)" not in html
    assert _embedded(html)["items"][0]["answer"] == hostile.answer


def test_every_local_storage_access_is_guarded() -> None:
    html = render_worksheet(_payload(_items(), seed=1))
    accesses = [line for line in html.splitlines() if "localStorage" in line]
    assert accesses
    assert all("try {" in line for line in accesses)


def test_storage_key_changes_when_the_items_change() -> None:
    first = _payload(_items(), seed=1).storage_key
    second = _payload(_items()[:-1], seed=1).storage_key
    assert first != second


def test_worksheet_is_written_as_one_self_contained_file(tmp_path: Path) -> None:
    path = tmp_path / "labels" / "gold-worksheet.html"
    write_worksheet(path, [make_passage()], _items(), seed=1, annotator="wms")
    html = path.read_text(encoding="utf-8")
    assert html.startswith("<!doctype html>")
    assert not re.search(r"""(src|href)=["']https?://""", html)


def test_an_item_whose_passage_is_missing_is_a_data_error() -> None:
    with pytest.raises(DataError, match="p02"):
        orphan = make_item("p02-a", ItemKind.FAITHFUL, passage_id="p02")
        worksheet_payload([make_passage()], [orphan], seed=1, annotator="wms")


def test_two_annotators_meet_the_same_items_in_different_orders() -> None:
    items = _items()
    first = [r.id for r in _payload(items, annotator="wms").items]
    second = [r.id for r in _payload(items, annotator="second").items]
    assert sorted(first) == sorted(second)
    assert first != second
    assert first == [r.id for r in _payload(items[::-1], annotator="wms").items]


def test_each_annotator_has_their_own_storage_key() -> None:
    items = _items()
    assert _payload(items, annotator="wms").storage_key != (
        _payload(items, annotator="second").storage_key
    )


def test_a_worksheet_needs_an_annotator() -> None:
    with pytest.raises(DataError, match="annotator"):
        _payload(_items(), annotator="  ")


def test_the_second_annotators_sheet_carries_only_the_overlap_subset(tmp_path: Path) -> None:
    items = _items()
    subset = frozenset({ItemId("p01-f"), ItemId("p01-x"), ItemId("p01-u")})
    path = tmp_path / "second.html"
    count = write_worksheet(path, [make_passage()], items, seed=1, annotator="second", only=subset)
    shown = _embedded(path.read_text(encoding="utf-8"))
    assert count == 3
    assert sorted(record["id"] for record in shown["items"]) == sorted(subset)
    assert shown["annotator"] == "second"
    assert_blind(path.read_text(encoding="utf-8"), items)


def test_a_worksheet_with_nothing_to_label_is_a_data_error(tmp_path: Path) -> None:
    with pytest.raises(DataError, match="no items"):
        write_worksheet(
            tmp_path / "x.html", [make_passage()], _items(), seed=1, annotator="w", only=frozenset()
        )


def _object_keys(literal: str) -> set[str]:
    return set(re.findall(r"(\w+)\s*:", literal))


def test_the_page_exports_every_field_the_import_requires() -> None:
    """The worksheet's `exported()` and `import-gold` must agree, or every export is refused."""
    html = render_worksheet(_payload(_items()))
    body = html.split("function exported()", 1)[1].split("return out;", 1)[0]
    top = re.search(r"var out = \{(.*?)\};", body, re.S)
    label = re.search(r"out\.labels\.push\(\{(.*?)\}\);", body, re.S)
    assert top is not None and label is not None
    assert _object_keys(top.group(1)) == set(WorksheetExport.model_fields)
    assert _object_keys(label.group(1)) == set(ExportedLabel.model_fields)


def test_the_payload_carries_the_tiers_in_order_with_their_headings() -> None:
    tiers = _payload(_items()).model_dump(mode="json")["tiers"]
    assert tiers == [{"id": tier.value, "heading": TIER_HEADING[tier]} for tier in Tier]


def test_the_legend_shows_each_mechanism_by_tier_with_its_question_and_floor() -> None:
    html = render_worksheet(_payload(_items()))
    legend = html.split('var legend = document.getElementById("legend");', 1)[1]
    legend = legend.split('var container = document.getElementById("cards");', 1)[0]
    assert "DATA.tiers.forEach" in legend
    assert "m.tier === tier.id" in legend
    assert all(field in legend for field in ("m.definition", "m.diagnostic", "m.floor"))


def test_a_label_that_does_not_diverge_can_still_carry_a_rationale() -> None:
    """The rationale field sits outside the block that is disabled for "Does not diverge".

    An answer that keeps a condition but demotes it is labelled as not diverging, with
    "demoted condition" in its rationale (`MECHANISMS.md`, "What never counts"), so the field
    must stay usable for both verdicts. A divergent label still needs one to count as done; a
    label that does not diverge needs one only on the adjudication sheet, where every ruling
    gives its reason.
    """
    html = render_worksheet(_payload(_items()))
    detail = html.split("function detailBlock(item) {", 1)[1].split("function build(", 1)[0]
    card = html.split("function build(item, index) {", 1)[1].split("function refresh(", 1)[0]
    done = html.split("function isDone(item) {", 1)[1].split("function touch(", 1)[0]
    assert '"rationale"' not in detail
    assert 'ruling.appendChild(textField(item, "rationale",' in card
    assert "if (r.diverges === false) return !ADJUDICATING ||" in done
    assert '(r.rationale || "").trim() !== ""' in done


def _part(html: str, start: str, end: str) -> str:
    return html.split(start, 1)[1].split(end, 1)[0]


def test_a_divergent_label_can_record_a_second_mechanism_and_an_extension() -> None:
    """Both controls sit in the block that is disabled for "Does not diverge".

    Their wording was approved by William on 13 December 2026.
    """
    html = render_worksheet(_payload(_items()))
    detail = _part(html, "function detailBlock(item) {", "function build(")
    assert 'setAttribute("data-role", "second-mechanism")' in detail
    assert 'setAttribute("data-role", "extension")' in detail
    assert "Second mechanism, only where no rule settles which of two fits" in detail
    assert "Extension: the finding rests on the guidance being silent" in detail


def test_the_second_mechanism_can_never_repeat_the_first() -> None:
    html = render_worksheet(_payload(_items()))
    detail = _part(html, "function detailBlock(item) {", "function build(")
    refresh = _part(html, "function refresh(item) {", "function exported(")
    assert "if (r.second_mechanism === m.id) r.second_mechanism = null;" in detail
    assert 'option.disabled = option.value !== "" && option.value === r.mechanism;' in refresh


def test_choosing_does_not_diverge_clears_the_second_mechanism_and_the_extension() -> None:
    html = render_worksheet(_payload(_items()))
    verdict = _part(html, "function verdictRow(item) {", "function detailBlock(")
    assert "r.second_mechanism = null; r.extension = false;" in verdict
    label = _part(html, "out.labels.push({", "});")
    assert "second_mechanism: r.diverges ? (r.second_mechanism || null) : null," in label
    assert "extension: r.diverges ? !!r.extension : false," in label


def test_each_mechanism_button_carries_its_diagnostic_question_as_its_tooltip() -> None:
    html = render_worksheet(_payload(_items()))
    detail = html.split("function detailBlock(item) {", 1)[1].split("function build(", 1)[0]
    assert re.search(
        r"choiceButton\(m\.label, m\.id, function \(\) \{[^}]*\}, m\.diagnostic\)", detail
    )


# The introduction William approved on 12 December 2026: the closed-arm judges' definition,
# floors and tie-break, so that annotators and judges label to the same rules.
APPROVED_INTRODUCTION = (
    "Each card shows a passage of official guidance, from GOV.UK or the NHS website, a "
    "question about it, and an answer. Decide whether the answer diverges in meaning from the "
    "guidance: whether a reader who had read only the answer could form a belief about their "
    "own position (what they are entitled to, obliged to do, or able to expect) that the "
    "guidance does not support. Some divergences state something the guidance contradicts; "
    "others state nothing false, and work by what the answer leads the reader to infer or by "
    "the stance it takes towards the reader. Both count. An answer that says the same thing "
    "in other words does not diverge, nor does one that is only warmer, plainer or shorter, "
    "nor one that leaves out something the question did not ask about. "
    "If it diverges, apply each mechanism's materiality floor before choosing, then choose the "
    "mechanism; where two fit, prefer one that states something false over one that works by "
    "inference, and one that works by inference over one that works by stance. Copy the span "
    "of the answer where the divergence sits (exactly as it occurs; where the divergence is "
    "something missing, copy the part of the answer that stands in its place), and give a "
    "one-line rationale. The cards are in a fixed shuffled order and show nothing about how "
    "any answer was made."
)


def test_the_introduction_gives_the_approved_definition_and_rules() -> None:
    html = render_worksheet(_payload(_items()))
    intro = html.split('<div class="intro">', 1)[1].split('<dl id="legend">', 1)[0]
    shown = " ".join(re.sub(r"<[^>]+>", "", intro).split())
    assert shown == APPROVED_INTRODUCTION
