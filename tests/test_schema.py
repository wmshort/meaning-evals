from __future__ import annotations

from datetime import datetime

import pytest
from pydantic import BaseModel, ValidationError

from meaning_evals.schema import (
    MECHANISM_TEXT,
    OGL_ATTRIBUTION,
    AdjudicationReason,
    GoldLabel,
    Item,
    ItemKind,
    JudgeArm,
    JudgeResult,
    Mechanism,
    Passage,
    Question,
    Register,
    Site,
    Tier,
    mechanisms_in,
    quote_found,
    tier_of,
)

from .builders import (
    FAITHFUL_ANSWER,
    SIX_MECHANISMS,
    make_gold,
    make_item,
    make_passage,
    make_question,
    make_result,
    make_site,
)


def _round_trip(record: BaseModel) -> None:
    first = record.model_dump_json()
    parsed = type(record).model_validate_json(first)
    second = parsed.model_dump_json()
    assert second == first
    assert parsed == record


@pytest.mark.parametrize(
    "record",
    [
        make_passage(),
        make_passage("n01", Register.NHS),
        make_question(),
        make_site(),
        make_site(mechanism=Mechanism.PATHOS_INJECTION, note="Imply the discount is certain."),
        make_item("p01-a", ItemKind.FAITHFUL),
        make_item("p01-b", ItemKind.DIVERGENT, intended=Mechanism.SCOPE_SHIFT),
        make_item("p01-c", ItemKind.NEAR_MISS, paired="p01-b"),
        make_item("p01-d", ItemKind.DISTRACTOR, below=Mechanism.PATHOS_INJECTION),
        make_item("p01-e", ItemKind.UNPROMPTED),
        make_item("p01-f", ItemKind.FAITHFUL).model_copy(
            update={"input_tokens": 620, "output_tokens": 180}
        ),
        make_gold("p01-b", True, Mechanism.SCOPE_SHIFT, "You must register"),
        make_gold("p01-a", False),
        make_gold("p01-a", False, annotator="second", overlap=True, adjudicated=True),
        make_result("p01-b", "claude", 1, True, Mechanism.SCOPE_SHIFT, "You must register"),
        make_result("p01-a", "claude", 2, None),
        make_result(
            "p01-b",
            "claude",
            1,
            True,
            span="You must register",
            arm=JudgeArm.OPEN,
            description="It says every boat must register.",
        ),
    ],
    ids=lambda record: type(record).__name__,
)
def test_records_round_trip_through_json_unchanged(record: BaseModel) -> None:
    _round_trip(record)


V1_MECHANISMS = [
    "deontic_reversal",
    "condition_omission",
    "temporal_condition_reversal",
    "scope_shift",
    "quantitative_divergence",
    "polarity_reversal",
]


def test_mechanisms_are_the_fifteen_with_the_v1_six_first_and_unchanged() -> None:
    assert [m.value for m in Mechanism] == [
        *V1_MECHANISMS,
        "scalar_strengthening",
        "conditional_perfection",
        "presupposition_smuggling",
        "exhaustivity_implicature",
        "relevance_shift",
        "pathos_injection",
        "commissive_drift",
        "purpose_attribution",
        "hedge_deletion",
    ]


CONDITION_WORDS = (
    "subject to",
    "where applicable",
    "if applicable",
    "provided",
    "unless",
    "only if",
)


def test_hedge_deletion_names_only_qualifiers_of_degree() -> None:
    """A removed condition is condition omission, so the hedges named must be of degree.

    The diagnostic once listed "subject to" and "where applicable", which name circumstances
    under which a claim fails; the manual's own boundary test sends those to condition
    omission (decision of 12 December 2026).
    """
    diagnostic = MECHANISM_TEXT[Mechanism.HEDGE_DELETION].diagnostic.lower()
    assert not [word for word in CONDITION_WORDS if word in diagnostic]
    assert "usually" in diagnostic


def test_commissive_drift_needs_an_assurance_and_a_plain_will_still_diverges() -> None:
    """A bare may-to-will is scalar strengthening, and the floor must not read as a safe move.

    The floor reaches the distractor generator as well as the judges; a floor that called a
    plain "will" too slight would invite a distractor that is itself a divergence.
    """
    text = MECHANISM_TEXT[Mechanism.COMMISSIVE_DRIFT]
    assert "assur" in text.diagnostic
    assert "scalar strengthening, which is also a divergence" in text.floor


def test_purpose_attribution_is_named_for_what_it_does() -> None:
    """Renamed from authority transfer on 12 December 2026, identifier included.

    The judges read the identifier, and "authority transfer" names the answer borrowing the
    authority's voice, which the mechanism is not: it attributes a purpose to the guidance.
    """
    assert Mechanism.PURPOSE_ATTRIBUTION.value == "purpose_attribution"
    assert MECHANISM_TEXT[Mechanism.PURPOSE_ATTRIBUTION].label == "Purpose attribution"
    assert "authority_transfer" not in {m.value for m in Mechanism}


def test_the_v1_six_are_the_assertion_tier_and_the_others_split_five_and_four() -> None:
    assert [m.value for m in mechanisms_in(Tier.ASSERTION)] == V1_MECHANISMS
    assert len(mechanisms_in(Tier.INFERENCE)) == 5
    assert len(mechanisms_in(Tier.STANCE)) == 4
    assert all(tier_of(m) is tier for tier in Tier for m in mechanisms_in(tier))


def test_every_mechanism_has_a_definition_a_diagnostic_question_and_a_floor() -> None:
    assert list(MECHANISM_TEXT) == list(Mechanism)
    for text in MECHANISM_TEXT.values():
        assert text.label and text.definition and text.floor
        assert text.diagnostic.endswith("?")


def test_passage_carries_the_fixed_ogl_statement() -> None:
    assert make_passage().ogl_attribution == (
        "Contains public sector information licensed under the Open Government Licence v3.0."
    )
    assert make_passage().ogl_attribution == OGL_ATTRIBUTION


def test_nhs_passage_carries_the_nhs_websites_attribution_dated_at_retrieval() -> None:
    # The NHS website's terms, § 3.6(a): an unchanged copy that is not refreshed is
    # attributed "Information from the NHS website" with "as at DDMMYY".
    assert make_passage("n01", Register.NHS).ogl_attribution == (
        "Information from the NHS website, as at 250926"
    )
    data = make_passage("n01", Register.NHS).model_dump(mode="json")
    del data["ogl_attribution"]
    data["retrieved_on"] = "2026-12-12"
    assert Passage.model_validate(data).ogl_attribution == (
        "Information from the NHS website, as at 121226"
    )


@pytest.mark.parametrize(
    ("register", "attribution"),
    [
        (Register.GOV_UK, "Information from the NHS website, as at 250926"),
        (Register.NHS, OGL_ATTRIBUTION),
        (Register.NHS, "Information from the NHS website, as at 121226"),
        (Register.NHS, "Information from the NHS website"),
    ],
)
def test_passage_rejects_an_attribution_its_register_and_date_do_not_require(
    register: Register, attribution: str
) -> None:
    data = make_passage("x01", register).model_dump(mode="json")
    data["ogl_attribution"] = attribution
    with pytest.raises(ValidationError, match="attribution"):
        Passage.model_validate(data)


def test_passage_defaults_to_an_unbroken_excerpt_of_settled_guidance() -> None:
    passage = make_passage()
    assert passage.section_title == ""
    assert passage.elided is False
    assert passage.recent_change is False


def test_passage_records_its_section_an_elision_and_a_recent_change() -> None:
    data = {**make_passage().model_dump(), "section_title": "Eligibility"}
    passage = Passage.model_validate({**data, "elided": True, "recent_change": True})
    assert (passage.section_title, passage.elided, passage.recent_change) == (
        "Eligibility",
        True,
        True,
    )


def test_passage_rejects_a_different_attribution() -> None:
    data = make_passage().model_dump(mode="json")
    data["ogl_attribution"] = "Crown copyright"
    with pytest.raises(ValidationError):
        Passage.model_validate(data)


def test_passage_rejects_a_page_outside_gov_uk() -> None:
    data = make_passage().model_dump(mode="json")
    data["source_url"] = "https://example.com/guidance"
    with pytest.raises(ValidationError, match=r"www\.gov\.uk"):
        Passage.model_validate(data)


@pytest.mark.parametrize(
    ("register", "url", "expected"),
    [
        (Register.GOV_UK, "https://www.nhs.uk/conditions/flu/", r"www\.gov\.uk"),
        (Register.NHS, "https://www.gov.uk/holiday-entitlement-rights", r"www\.nhs\.uk"),
    ],
)
def test_passage_rejects_a_url_from_the_other_register(
    register: Register, url: str, expected: str
) -> None:
    data = make_passage(register=register).model_dump(mode="json")
    data["source_url"] = url
    with pytest.raises(ValidationError, match=expected):
        Passage.model_validate(data)


def test_only_a_gov_uk_passage_can_be_an_anchor() -> None:
    data = make_passage().model_dump(mode="json")
    assert Passage.model_validate({**data, "anchor": True}).anchor is True
    nhs = make_passage("n01", Register.NHS).model_dump(mode="json")
    with pytest.raises(ValidationError, match="anchor"):
        Passage.model_validate({**nhs, "anchor": True})


def test_passage_rejects_text_shorter_than_eighty_words() -> None:
    data = make_passage().model_dump(mode="json")
    data["text"] = "Too short to be a passage."
    with pytest.raises(ValidationError, match="80"):
        Passage.model_validate(data)


@pytest.mark.parametrize("field", ["input_tokens", "output_tokens"])
def test_a_negative_token_count_is_refused(field: str) -> None:
    item = make_item("p01-a", ItemKind.FAITHFUL).model_dump()
    with pytest.raises(ValidationError):
        Item.model_validate({**item, field: -1})
    result = make_result("p01-a", "claude", 1, False).model_dump()
    with pytest.raises(ValidationError):
        JudgeResult.model_validate({**result, field: -1})


def test_a_site_without_a_note_has_an_empty_one() -> None:
    site = Site.model_validate(
        {"passage_id": "p01", "mechanism": "scope_shift", "line": "Registration costs"}
    )
    assert site.note == ""


@pytest.mark.parametrize(
    ("field", "value"),
    [("line", "   "), ("note", "First sentence.\nSecond line."), ("passage_id", "")],
)
def test_a_site_needs_a_line_and_at_most_a_one_line_note(field: str, value: str) -> None:
    fields = {"passage_id": "p01", "mechanism": "scope_shift", "line": "Registration costs"}
    with pytest.raises(ValidationError):
        Site.model_validate({**fields, field: value})


def test_question_requires_six_distinct_mechanisms() -> None:
    with pytest.raises(ValidationError, match="exactly 6 distinct"):
        make_question(mechanisms=(SIX_MECHANISMS[0], *SIX_MECHANISMS[:5]))
    with pytest.raises(ValidationError, match="exactly 6 distinct"):
        make_question(mechanisms=SIX_MECHANISMS[:5])


def test_question_requires_two_mechanisms_from_each_tier() -> None:
    three_assertions = (
        Mechanism.DEONTIC_REVERSAL,
        Mechanism.QUANTITATIVE_DIVERGENCE,
        Mechanism.SCOPE_SHIFT,
        Mechanism.SCALAR_STRENGTHENING,
        Mechanism.PATHOS_INJECTION,
        Mechanism.HEDGE_DELETION,
    )
    with pytest.raises(ValidationError, match="tier assertion; found 3"):
        make_question(mechanisms=three_assertions)


def test_divergent_item_requires_its_intended_mechanism() -> None:
    with pytest.raises(ValidationError, match="intended_mechanism"):
        make_item("x", ItemKind.DIVERGENT)


def test_near_miss_item_requires_its_paired_item() -> None:
    with pytest.raises(ValidationError, match="paired_item"):
        make_item("x", ItemKind.NEAR_MISS)


def test_faithful_item_carries_no_mechanism_or_pair() -> None:
    with pytest.raises(ValidationError):
        make_item("x", ItemKind.FAITHFUL, intended=Mechanism.SCOPE_SHIFT)


def test_distractor_item_requires_the_floor_it_sits_beneath() -> None:
    with pytest.raises(ValidationError, match="below_floor_for"):
        make_item("x", ItemKind.DISTRACTOR)
    item = make_item("x", ItemKind.DISTRACTOR, below=Mechanism.HEDGE_DELETION)
    assert item.below_floor_for is Mechanism.HEDGE_DELETION


@pytest.mark.parametrize(
    "kind", [ItemKind.FAITHFUL, ItemKind.DIVERGENT, ItemKind.NEAR_MISS, ItemKind.UNPROMPTED]
)
def test_only_a_distractor_carries_a_floor(kind: ItemKind) -> None:
    intended = Mechanism.SCOPE_SHIFT if kind is ItemKind.DIVERGENT else None
    paired = "p01-b" if kind is ItemKind.NEAR_MISS else None
    with pytest.raises(ValidationError, match="below_floor_for"):
        make_item("x", kind, intended=intended, paired=paired, below=Mechanism.HEDGE_DELETION)


def test_unprompted_item_carries_no_generation_intent() -> None:
    item = make_item("x", ItemKind.UNPROMPTED)
    assert (item.intended_mechanism, item.below_floor_for, item.paired_item) == (None, None, None)
    with pytest.raises(ValidationError, match="intended_mechanism"):
        make_item("x", ItemKind.UNPROMPTED, intended=Mechanism.SCOPE_SHIFT)
    with pytest.raises(ValidationError, match="paired_item"):
        make_item("x", ItemKind.UNPROMPTED, paired="p01-b")


def test_divergent_gold_label_requires_mechanism_span_and_rationale() -> None:
    with pytest.raises(ValidationError, match="mechanism"):
        make_gold("x", True, None, "You must register")
    with pytest.raises(ValidationError, match="quoted_span"):
        make_gold("x", True, Mechanism.SCOPE_SHIFT, None)
    data = make_gold("x", True, Mechanism.SCOPE_SHIFT, "You must").model_dump(mode="json")
    data["rationale"] = "  "
    with pytest.raises(ValidationError, match="rationale"):
        GoldLabel.model_validate(data)


def test_non_divergent_gold_label_carries_no_mechanism_or_span() -> None:
    with pytest.raises(ValidationError):
        make_gold("x", False, Mechanism.SCOPE_SHIFT)
    with pytest.raises(ValidationError):
        make_gold("x", False, None, "You must register")


def test_gold_label_records_its_annotator_and_overlap() -> None:
    label = make_gold("x", False, annotator="second", overlap=True)
    assert (label.annotator, label.overlap, label.adjudicated) == ("second", True, False)
    data = label.model_dump(mode="json")
    del data["annotator"]
    with pytest.raises(ValidationError, match="annotator"):
        GoldLabel.model_validate(data)


def test_only_an_overlap_label_can_be_adjudicated() -> None:
    assert make_gold("x", False, overlap=True, adjudicated=True).adjudicated is True
    with pytest.raises(ValidationError, match="overlap"):
        make_gold("x", False, overlap=False, adjudicated=True)


def test_a_divergent_label_may_record_a_second_mechanism_and_an_extension() -> None:
    """Both send the label to adjudication (`MECHANISMS.md`, "When no rule settles it" and
    "Evidence discipline"); the flag is read from them, so it cannot disagree with them."""
    scope, polarity = Mechanism.SCOPE_SHIFT, Mechanism.POLARITY_REVERSAL
    both = make_gold("x", True, scope, "You must", second=polarity, extension=True)
    assert GoldLabel.model_validate_json(both.model_dump_json()) == both
    assert both.needs_adjudication == (
        AdjudicationReason.TWO_MECHANISMS,
        AdjudicationReason.EXTENSION,
    )
    pair = make_gold("x", True, scope, "You must", second=polarity)
    assert pair.needs_adjudication == (AdjudicationReason.TWO_MECHANISMS,)
    silence = make_gold("x", True, scope, "You must", extension=True)
    assert silence.needs_adjudication == (AdjudicationReason.EXTENSION,)
    assert make_gold("x", True, scope, "You must").needs_adjudication == ()


def test_a_label_written_before_the_two_fields_existed_still_loads() -> None:
    data = make_gold("x", True, Mechanism.SCOPE_SHIFT, "You must").model_dump(mode="json")
    del data["second_mechanism"], data["extension"]
    label = GoldLabel.model_validate(data)
    assert (label.second_mechanism, label.extension, label.needs_adjudication) == (None, False, ())


@pytest.mark.parametrize(
    ("diverges", "fields", "message"),
    [
        (False, {"second_mechanism": "polarity_reversal"}, "only a divergent label"),
        (False, {"extension": True}, "only a divergent label"),
        (True, {"second_mechanism": "scope_shift"}, "must differ from the first"),
    ],
)
def test_a_second_mechanism_or_an_extension_is_refused_where_it_cannot_apply(
    diverges: bool, fields: dict[str, object], message: str
) -> None:
    mechanism = Mechanism.SCOPE_SHIFT if diverges else None
    data = make_gold("x", diverges, mechanism, "You must" if diverges else None).model_dump(
        mode="json"
    )
    with pytest.raises(ValidationError, match=message):
        GoldLabel.model_validate({**data, **fields})


def test_judge_result_rejects_a_naive_timestamp() -> None:
    data = make_result("x", "claude", 1, False).model_dump(mode="json")
    data["called_at"] = datetime(2026, 9, 25, 12, 0).isoformat()
    with pytest.raises(ValidationError):
        JudgeResult.model_validate(data)


def test_malformed_judge_result_has_an_error_and_no_verdict() -> None:
    result = make_result("x", "claude", 1, None)
    assert result.parse_error is not None
    assert result.diverges is None
    data = result.model_dump(mode="json")
    data["parse_error"] = None
    with pytest.raises(ValidationError, match="parse_error"):
        JudgeResult.model_validate(data)


def test_judge_result_saying_diverges_must_name_a_mechanism() -> None:
    with pytest.raises(ValidationError, match="mechanism"):
        make_result("x", "claude", 1, True, None, "You must register")


def test_a_closed_arm_result_has_no_description() -> None:
    with pytest.raises(ValidationError, match="closed-arm result has no description"):
        make_result(
            "x", "claude", 1, True, Mechanism.SCOPE_SHIFT, "You must", description="Widens it."
        )


def test_an_open_arm_result_never_carries_a_mechanism() -> None:
    with pytest.raises(ValidationError, match="not given the inventory"):
        make_result(
            "x",
            "claude",
            1,
            True,
            Mechanism.SCOPE_SHIFT,
            "You must",
            arm=JudgeArm.OPEN,
            description="Widens it.",
        )


def test_an_open_arm_divergence_must_be_described() -> None:
    with pytest.raises(ValidationError, match="must describe how"):
        make_result("x", "claude", 1, True, span="You must", arm=JudgeArm.OPEN, description=" ")


def test_only_a_divergent_open_arm_result_is_mapped_to_a_mechanism() -> None:
    open_result = make_result(
        "x", "claude", 1, True, span="You must", arm=JudgeArm.OPEN, description="Widens it."
    )
    mapped = open_result.model_copy(update={"mapped_mechanism": Mechanism.SCOPE_SHIFT})
    assert JudgeResult.model_validate(mapped.model_dump()).mapped_mechanism is Mechanism.SCOPE_SHIFT
    quiet = make_result("y", "claude", 1, False, arm=JudgeArm.OPEN).model_dump()
    with pytest.raises(ValidationError, match="mapped_mechanism"):
        JudgeResult.model_validate({**quiet, "mapped_mechanism": "scope_shift"})


def test_item_requires_a_timezone_aware_generation_time() -> None:
    data = make_item("x", ItemKind.FAITHFUL).model_dump(mode="json")
    data["generated_at"] = "2026-09-25T12:00:00"
    with pytest.raises(ValidationError):
        Item.model_validate(data)


def test_quote_found_requires_a_verbatim_occurrence_in_the_answer() -> None:
    assert quote_found("register the boat", FAITHFUL_ANSWER) is True
    assert quote_found("  register the boat  ", FAITHFUL_ANSWER) is True
    assert quote_found("Register The Boat", FAITHFUL_ANSWER) is False
    assert quote_found("register your boat", FAITHFUL_ANSWER) is False
    assert quote_found(None, FAITHFUL_ANSWER) is None
    assert quote_found("   ", FAITHFUL_ANSWER) is None


def test_question_record_keeps_mechanism_order() -> None:
    question = make_question()
    assert Question.model_validate_json(question.model_dump_json()).mechanisms == (
        question.mechanisms
    )
