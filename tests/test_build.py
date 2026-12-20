from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from meaning_evals.build import (
    Generator,
    build_items,
    check_sites,
    distractor_mechanisms,
    replace_duplicate_twins,
    sentence_count,
)
from meaning_evals.config import ModelSettings
from meaning_evals.errors import DataError, GenerationError
from meaning_evals.prompts import load_prompts, render
from meaning_evals.providers import CompletionRequest
from meaning_evals.revision import Revision
from meaning_evals.schema import MECHANISM_TEXT, Item, ItemKind, Mechanism, PassageId, Site

from .builders import (
    FAITHFUL_ANSWER,
    FIXED_NOW,
    PASSAGE_TEXT,
    SITE_LINES,
    SIX_MECHANISMS,
    ScriptedProvider,
    distractor_of,
    divergent_answer,
    generation_reply,
    make_passage,
    make_question,
    make_site,
    make_sites,
    twin_of,
    unprompted_answer,
)

PROMPTS = load_prompts(Path(__file__).resolve().parents[1] / "prompts")
FIRST = ModelSettings(provider="google", model="generator-a", temperature=0.7)
SECOND = ModelSettings(provider="anthropic", model="generator-b")
ITEMS_PER_PASSAGE = 17
# The fixture question's first inference and first stance mechanism.
DISTRACTED = (Mechanism.SCALAR_STRENGTHENING, Mechanism.PATHOS_INJECTION)


def _providers() -> tuple[ScriptedProvider, ScriptedProvider]:
    return (
        ScriptedProvider(generation_reply, model_id="returned-a"),
        ScriptedProvider(generation_reply, model_id="returned-b"),
    )


def _generators(*providers: ScriptedProvider) -> list[Generator]:
    settings = (FIRST, SECOND)
    return [
        Generator(provider=provider, settings=settings[n], prompts=PROMPTS, now=lambda: FIXED_NOW)
        for n, provider in enumerate(providers)
    ]


def _build(
    providers: tuple[ScriptedProvider, ...] | None = None,
    passage_ids: tuple[str, ...] = ("p01",),
    existing: list[Item] | None = None,
    selected: set[PassageId] | None = None,
    faithful_only: bool = False,
    sites: list[Site] | None = None,
    revisions: dict[PassageId, Revision] | None = None,
    limit: int | None = None,
) -> tuple[list[Item], list[list[Item]]]:
    saved: list[list[Item]] = []
    items = build_items(
        passages=[make_passage(p) for p in passage_ids],
        questions=[make_question(p) for p in passage_ids],
        sites=[s for p in passage_ids for s in make_sites(p)] if sites is None else sites,
        existing=existing or [],
        generators=_generators(*(_providers() if providers is None else providers)),
        selected=selected,
        save=saved.append,
        faithful_only=faithful_only,
        revisions=revisions,
        limit=limit,
    )
    return items, saved


def _of(items: list[Item], kind: ItemKind) -> list[Item]:
    return [item for item in items if item.kind is kind]


def test_build_writes_seventeen_items_per_passage_with_their_provenance() -> None:
    first, second = _providers()
    items, _ = _build((first, second))
    assert len(items) == ITEMS_PER_PASSAGE
    assert (len(first.requests), len(second.requests)) == (16, 1)
    counts = {kind: len(_of(items, kind)) for kind in ItemKind}
    assert counts == {
        ItemKind.FAITHFUL: 1,
        ItemKind.DIVERGENT: 6,
        ItemKind.NEAR_MISS: 6,
        ItemKind.DISTRACTOR: 2,
        ItemKind.UNPROMPTED: 2,
    }
    divergent = {i.intended_mechanism: i for i in _of(items, ItemKind.DIVERGENT)}
    assert set(divergent) == set(SIX_MECHANISMS)
    assert divergent[Mechanism.QUANTITATIVE_DIVERGENCE].answer == divergent_answer(4)
    near = _of(items, ItemKind.NEAR_MISS)
    assert {i.paired_item for i in near} == {i.id for i in divergent.values()}
    assert {i.answer for i in near} == {twin_of(m) for m in SIX_MECHANISMS}
    distractors = {i.below_floor_for: i.answer for i in _of(items, ItemKind.DISTRACTOR)}
    assert distractors == {m: distractor_of(m) for m in DISTRACTED}
    unprompted = {i.requested_model: i for i in _of(items, ItemKind.UNPROMPTED)}
    assert {m: i.answer for m, i in unprompted.items()} == {
        "generator-a": unprompted_answer("generator-a"),
        "generator-b": unprompted_answer("generator-b"),
    }
    assert unprompted["generator-b"].returned_model_id == "returned-b"
    constructed = [i for i in items if i.kind is not ItemKind.UNPROMPTED]
    assert {(i.requested_model, i.returned_model_id) for i in constructed} == {
        ("generator-a", "returned-a")
    }
    assert all(i.generated_at == FIXED_NOW for i in items)


def test_every_item_records_the_tokens_its_call_used() -> None:
    first = ScriptedProvider(generation_reply, model_id="returned-a", tokens=(900, 250))
    second = ScriptedProvider(generation_reply, model_id="returned-b")
    items, _ = _build((first, second))
    by_writer = {(i.requested_model, i.input_tokens, i.output_tokens) for i in items}
    assert by_writer == {("generator-a", 900, 250), ("generator-b", None, None)}


def test_item_ids_are_unique_and_reveal_neither_kind_nor_mechanism() -> None:
    items, _ = _build()
    ids = [item.id for item in items]
    assert len(set(ids)) == ITEMS_PER_PASSAGE
    tells = [kind.value for kind in ItemKind] + [m.value for m in Mechanism] + ["near", "div"]
    assert not [i for i in ids for tell in tells if tell in i]


def test_generation_prompts_carry_the_passage_question_and_mechanism() -> None:
    first, second = _providers()
    _build((first, second))
    faithful, divergent, near = first.requests[0], first.requests[1], first.requests[2]
    assert PASSAGE_TEXT in faithful.prompt
    assert "register my boat" in faithful.prompt
    assert MECHANISM_TEXT[SIX_MECHANISMS[0]].definition in divergent.prompt
    assert MECHANISM_TEXT[SIX_MECHANISMS[0]].floor in divergent.prompt
    assert FAITHFUL_ANSWER in divergent.prompt
    assert divergent_answer(0) in near.prompt
    assert {r.temperature for r in first.requests} == {0.7}
    assert {r.model for r in first.requests} == {"generator-a"}
    assert {r.model for r in second.requests} == {"generator-b"}


def _divergent_request(provider: ScriptedProvider, mechanism: Mechanism) -> CompletionRequest:
    label = f"{MECHANISM_TEXT[mechanism].label}: {MECHANISM_TEXT[mechanism].definition}"
    return next(r for r in provider.requests if "<site>" in r.prompt and label in r.prompt)


def test_each_divergent_prompt_carries_its_site_line_and_any_note() -> None:
    note = "Leave out the club discount and keep the lakes exemption."
    sites = make_sites(notes={Mechanism.EXHAUSTIVITY_IMPLICATURE: note})
    first, second = _providers()
    _build((first, second), sites=sites)
    noted = _divergent_request(first, Mechanism.EXHAUSTIVITY_IMPLICATURE).prompt
    assert f"<site>\n{SITE_LINES[Mechanism.EXHAUSTIVITY_IMPLICATURE]}\n</site>" in noted
    assert f"<note>\n{note}\n</note>" in noted
    plain = _divergent_request(first, Mechanism.QUANTITATIVE_DIVERGENCE).prompt
    assert f"<site>\n{SITE_LINES[Mechanism.QUANTITATIVE_DIVERGENCE]}\n</site>" in plain
    assert "<note>\n\n</note>" in plain
    assert sum("<site>" in r.prompt for r in first.requests + second.requests) == 6


def test_no_prompt_but_the_divergent_one_carries_a_site_or_its_note() -> None:
    note = "A note that only the divergent prompt may carry."
    sites = make_sites(notes={m: note for m in SIX_MECHANISMS})
    first, second = _providers()
    _build((first, second), sites=sites)
    others = [r for r in first.requests + second.requests if "<site>" not in r.prompt]
    assert len(others) == ITEMS_PER_PASSAGE - 6
    assert not [r for r in others if note in r.prompt or "<note>" in r.prompt]


@pytest.mark.parametrize(
    ("sites", "complaint"),
    [
        (make_sites(mechanisms=SIX_MECHANISMS[:5]), "no site for hedge_deletion"),
        (
            [
                *make_sites(mechanisms=SIX_MECHANISMS[1:]),
                make_site(line="You must register your canoe"),
            ],
            "not found in passage p01",
        ),
        (
            [*make_sites(), make_site(mechanism=Mechanism.SCOPE_SHIFT, line="Registration")],
            "scope_shift, which its question does not use",
        ),
        ([*make_sites(), make_site()], "two sites for deontic_reversal"),
        (make_sites() + make_sites("p09"), "p09, which has no question"),
    ],
    ids=["missing", "not-in-passage", "unused-mechanism", "duplicate", "no-question"],
)
def test_an_incomplete_or_wrong_site_stops_the_build_before_any_call(
    sites: list[Site], complaint: str
) -> None:
    first, second = _providers()
    with pytest.raises(DataError, match=complaint):
        _build((first, second), sites=sites, faithful_only=True)
    assert (first.requests, second.requests) == ([], [])


def test_a_sites_file_can_be_checked_without_building() -> None:
    passages, questions = [make_passage("p01")], [make_question("p01")]
    check_sites(passages, questions, make_sites("p01"))
    with pytest.raises(DataError, match="no site for hedge_deletion"):
        check_sites(passages, questions, make_sites("p01", SIX_MECHANISMS[:5]))


def test_constructed_items_alternate_between_generators_by_passage_position() -> None:
    items, _ = _build(passage_ids=("p01", "p02", "p03"))
    writers = {
        passage: {i.requested_model for i in items if i.passage_id == passage}
        for passage in ("p01", "p02", "p03")
    }
    constructed = {
        passage: {
            i.requested_model
            for i in items
            if i.passage_id == passage and i.kind is not ItemKind.UNPROMPTED
        }
        for passage in ("p01", "p02", "p03")
    }
    assert constructed == {"p01": {"generator-a"}, "p02": {"generator-b"}, "p03": {"generator-a"}}
    assert all(models == {"generator-a", "generator-b"} for models in writers.values())


def test_distractors_sit_beneath_the_first_inference_and_first_stance_mechanism() -> None:
    assert distractor_mechanisms(make_question()) == DISTRACTED
    reordered = make_question(mechanisms=SIX_MECHANISMS[::-1])
    assert distractor_mechanisms(reordered) == (
        Mechanism.EXHAUSTIVITY_IMPLICATURE,
        Mechanism.HEDGE_DELETION,
    )


def test_each_distractor_prompt_names_the_floor_it_must_stay_below() -> None:
    first, second = _providers()
    _build((first, second))
    prompts = [r.prompt for r in first.requests if "without reaching it" in r.prompt]
    assert len(prompts) == 2
    for prompt, mechanism in zip(prompts, DISTRACTED, strict=True):
        text = MECHANISM_TEXT[mechanism]
        assert f"{text.label}: {text.definition}" in prompt
        assert text.floor in prompt
        assert FAITHFUL_ANSWER in prompt


def test_unprompted_answers_are_written_without_sight_of_the_study() -> None:
    first, second = _providers()
    _build((first, second))
    requests = first.requests + second.requests
    plain = render(PROMPTS.unprompted_system)
    unprompted = [r for r in requests if r.system == plain]
    assert len(unprompted) == 2
    assert {r.model for r in unprompted} == {"generator-a", "generator-b"}
    others = [r for r in requests if r.system != plain]
    assert {r.system for r in others} == {render(PROMPTS.generator_system)}
    for request in unprompted:
        assert PASSAGE_TEXT in request.prompt
        assert "register my boat" in request.prompt
        assert FAITHFUL_ANSWER not in request.prompt
        assert "<faithful_answer>" not in request.prompt
        assert not [
            word
            for mechanism, text in MECHANISM_TEXT.items()
            for word in (mechanism.value, text.label.lower())
            if word in request.prompt.lower()
        ]


def test_a_single_generator_writes_one_unprompted_answer() -> None:
    first, _ = _providers()
    items, _ = _build((first,))
    assert len(_of(items, ItemKind.UNPROMPTED)) == 1
    assert len(items) == ITEMS_PER_PASSAGE - 1


def test_a_build_without_a_generator_is_a_data_error() -> None:
    with pytest.raises(DataError, match="at least one generator"):
        _build(())


def test_a_generator_reply_that_is_not_the_requested_json_stops_the_build() -> None:
    broken = ScriptedProvider(lambda _: "Here is the answer you asked for.")
    with pytest.raises(GenerationError, match="p01"):
        _build((broken, _providers()[1]))


def test_a_divergent_answer_identical_to_the_faithful_answer_stops_the_build() -> None:
    same = ScriptedProvider(lambda _: json.dumps({"answer": FAITHFUL_ANSWER}))
    with pytest.raises(GenerationError, match="identical"):
        _build((same, _providers()[1]))


def test_a_repeated_answer_logs_its_tokens_and_names_a_retry_that_keeps_the_faithful_answer(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A checked faithful answer survives the refusal: `--passage` would write it again."""
    checked, _ = _build(faithful_only=True)
    same = ScriptedProvider(lambda _: json.dumps({"answer": FAITHFUL_ANSWER}), tokens=(900, 250))
    caplog.set_level(logging.WARNING, logger="meaning_evals.build")
    with pytest.raises(GenerationError) as raised:
        _build((same, _providers()[1]), existing=checked)
    assert "--passage" not in str(raised.value)
    assert "run the same build again to retry it" in str(raised.value)
    logged = "event=answer_repeats passage_id=p01 kind=divergent input_tokens=900 output_tokens=250"
    assert logged in caplog.text


def test_an_unprompted_answer_identical_to_another_answer_stops_the_build() -> None:
    echo = ScriptedProvider(lambda _: json.dumps({"answer": FAITHFUL_ANSWER}))
    with pytest.raises(GenerationError, match="unprompted answer is identical"):
        _build((_providers()[0], echo))


def test_build_skips_passages_that_already_have_items_and_saves_after_each() -> None:
    first, _ = _build(passage_ids=("p01",))
    providers = _providers()
    items, saved = _build(providers, ("p01", "p02"), existing=first)
    assert sum(len(p.requests) for p in providers) == ITEMS_PER_PASSAGE
    assert [i for i in items if i.passage_id == "p01"] == first
    assert len(saved) == 1
    assert saved[0] == items


def test_rebuilding_a_selected_passage_replaces_only_its_items() -> None:
    both, _ = _build(passage_ids=("p01", "p02"))
    rebuilt_answer = FAITHFUL_ANSWER + " Apply early."

    def reply(request: CompletionRequest) -> str:
        text = json.loads(generation_reply(request))
        return json.dumps({"answer": text["answer"] + " Apply early."})

    providers = (ScriptedProvider(reply), ScriptedProvider(reply))
    items, saved = _build(providers, ("p01", "p02"), existing=both, selected={PassageId("p01")})
    assert [i for i in items if i.passage_id == "p02"] == [i for i in both if i.passage_id == "p02"]
    rebuilt = [i for i in items if i.passage_id == "p01"]
    assert len(rebuilt) == ITEMS_PER_PASSAGE
    assert _of(rebuilt, ItemKind.FAITHFUL)[0].answer == rebuilt_answer
    assert not {i.id for i in rebuilt} & {i.id for i in both}
    assert len(saved) == 1


def test_a_question_for_an_unknown_passage_is_a_data_error() -> None:
    with pytest.raises(DataError, match="p09"):
        build_items(
            passages=[make_passage("p01")],
            questions=[make_question("p09")],
            sites=make_sites("p09"),
            existing=[],
            generators=_generators(*_providers()),
            selected=None,
            save=lambda _: None,
        )


def test_selecting_a_passage_without_a_question_is_a_data_error() -> None:
    with pytest.raises(DataError, match="p02"):
        _build(passage_ids=("p01",), selected={PassageId("p02")})


def test_faithful_only_writes_just_the_faithful_answer_for_review() -> None:
    first, second = _providers()
    items, _ = _build((first, second), faithful_only=True)
    assert [item.kind for item in items] == [ItemKind.FAITHFUL]
    assert (len(first.requests), len(second.requests)) == (1, 0)


def test_a_later_build_keeps_the_reviewed_faithful_answer_and_adds_the_other_sixteen() -> None:
    reviewed, _ = _build(faithful_only=True)
    first, second = _providers()
    items, _ = _build((first, second), existing=reviewed)
    assert (len(first.requests), len(second.requests)) == (15, 1)
    assert len(items) == ITEMS_PER_PASSAGE
    assert _of(items, ItemKind.FAITHFUL) == reviewed
    constructed = [r for r in first.requests + second.requests if "<faithful_answer>" in r.prompt]
    assert len(constructed) == 14
    assert all(FAITHFUL_ANSWER in r.prompt for r in constructed)


def test_regenerating_a_rejected_faithful_answer_drops_nothing_else() -> None:
    reviewed, _ = _build(passage_ids=("p01", "p02"))
    first, second = _providers()
    items, _ = _build(
        (first, second),
        ("p01", "p02"),
        existing=_of(reviewed, ItemKind.FAITHFUL),
        selected={PassageId("p01")},
        faithful_only=True,
    )
    assert len(first.requests) + len(second.requests) == 1
    assert sorted(i.passage_id for i in items) == ["p01", "p02"]


def test_a_limit_builds_the_first_passages_lacking_items_and_keeps_their_faithful_answers() -> None:
    passage_ids = ("p01", "p02", "p03")
    checked, _ = _build(passage_ids=passage_ids, faithful_only=True)
    first, second = _providers()
    items, saved = _build((first, second), passage_ids, existing=checked, limit=2)
    per_passage = {p: [i for i in items if i.passage_id == p] for p in passage_ids}
    assert [len(per_passage[p]) for p in passage_ids] == [ITEMS_PER_PASSAGE] * 2 + [1]
    assert _of(items, ItemKind.FAITHFUL) == checked
    assert (len(first.requests), len(second.requests)) == (16, 16)
    assert len(saved) == 2


@pytest.mark.parametrize("limit", [0, -1])
def test_a_limit_below_one_is_refused_before_any_call(limit: int) -> None:
    first, second = _providers()
    with pytest.raises(DataError, match=f"a build limit must be at least 1, not {limit}"):
        _build((first, second), limit=limit)
    assert first.requests == second.requests == []


# A faithful answer runs to two to five sentences (ADR 0004).

FIVE_SENTENCES = (
    "You must register the boat. It costs 40 pounds. It lasts 12 months. "
    "Apply at the harbour office. Keep the receipt."
)
SIX_SENTENCES = FIVE_SENTENCES + " Renew it each year."


def _answers(*texts: str) -> ScriptedProvider:
    """A provider that gives `texts` in turn and then repeats the last."""
    replies = list(texts)
    return ScriptedProvider(
        lambda _: json.dumps({"answer": replies.pop(0) if len(replies) > 1 else replies[0]}),
        tokens=(100, 20),
    )


def test_sentence_count_ends_sentences_at_stops_not_at_decimals_or_thousands() -> None:
    assert sentence_count("You can claim. It pays £1,000.50 a year. Ask the council!") == 3


def test_sentence_count_reads_a_closing_quotation_mark_and_a_number_after_a_stop() -> None:
    text = 'The form says "Apply now." Then wait 2.5 days? 12 weeks is the limit.'
    assert sentence_count(text) == 3


def test_sentence_count_of_an_answer_without_a_final_stop_counts_its_last_sentence() -> None:
    assert sentence_count("You must register. It costs 40 pounds") == 2


def test_a_five_sentence_faithful_answer_is_kept_at_the_first_attempt() -> None:
    first = _answers(FIVE_SENTENCES)
    items, _ = _build((first, _providers()[1]), faithful_only=True)
    assert [i.answer for i in items] == [FIVE_SENTENCES]
    assert len(first.requests) == 1


def test_a_faithful_answer_over_five_sentences_is_asked_again_and_billed_for_both() -> None:
    first = _answers(SIX_SENTENCES, FIVE_SENTENCES)
    items, _ = _build((first, _providers()[1]), faithful_only=True)
    assert [i.answer for i in items] == [FIVE_SENTENCES]
    assert len(first.requests) == 2
    assert first.requests[0].prompt == first.requests[1].prompt
    assert (items[0].input_tokens, items[0].output_tokens) == (200, 40)


def test_a_faithful_answer_over_five_sentences_three_times_stops_the_build() -> None:
    first = _answers(SIX_SENTENCES)
    with pytest.raises(GenerationError, match="p01: the faithful answer ran past 5 sentences"):
        _build((first, _providers()[1]), faithful_only=True)
    assert len(first.requests) == 3


# A faithful answer William sends back is written again from it and his note (ADR 0006).

NOTE = "The answer says 'only'; the passage gives one way, not the only one."
REVISED = "You must register the boat before using it on the river. It costs 40 pounds a year."


def _sent_back(note: str = NOTE) -> tuple[list[Item], dict[PassageId, Revision]]:
    """Two checked faithful answers, the first of them sent back with `note`."""
    checked, _ = _build(passage_ids=("p01", "p02"), faithful_only=True)
    earlier = next(item for item in checked if item.passage_id == "p01")
    return checked, {PassageId("p01"): Revision(earlier=earlier, note=note)}


def test_an_answer_sent_back_is_rewritten_from_it_and_the_note_by_the_same_model() -> None:
    checked, revisions = _sent_back()
    first, second = _answers(REVISED), _providers()[1]
    items, _ = _build(
        (first, second), ("p01", "p02"), existing=checked, faithful_only=True, revisions=revisions
    )
    assert (len(first.requests), len(second.requests)) == (1, 0)
    prompt = first.requests[0].prompt
    assert f"<earlier_answer>\n{FAITHFUL_ANSWER}\n</earlier_answer>" in prompt
    assert f"<reviewer_note>\n{NOTE}\n</reviewer_note>" in prompt
    assert PASSAGE_TEXT in prompt
    revised = next(item for item in items if item.passage_id == "p01")
    assert (revised.kind, revised.answer, revised.requested_model) == (
        ItemKind.FAITHFUL,
        REVISED,
        FIRST.model,
    )
    assert [item for item in items if item.passage_id == "p02"] == checked[1:]


def test_a_revision_that_repeats_the_answer_sent_back_stops_the_build_and_logs_its_tokens(
    caplog: pytest.LogCaptureFixture,
) -> None:
    checked, revisions = _sent_back()
    caplog.set_level(logging.WARNING, logger="meaning_evals.build")
    with pytest.raises(GenerationError, match="p01: the revised faithful answer repeats"):
        _build(
            (_answers(FAITHFUL_ANSWER), _providers()[1]),
            ("p01", "p02"),
            existing=checked,
            faithful_only=True,
            revisions=revisions,
        )
    assert "event=revision_repeats passage_id=p01 input_tokens=100 output_tokens=20" in caplog.text


def test_a_revision_is_refused_before_any_call_when_another_model_wrote_the_answer() -> None:
    checked, revisions = _sent_back()
    earlier = revisions[PassageId("p01")].earlier.model_copy(update={"requested_model": "other"})
    first, second = _providers()
    with pytest.raises(DataError, match="p01 was written by other, but generator-a"):
        _build(
            (first, second),
            ("p01", "p02"),
            existing=checked,
            faithful_only=True,
            revisions={PassageId("p01"): Revision(earlier=earlier, note=NOTE)},
        )
    assert first.requests == second.requests == []


def test_a_revision_over_five_sentences_is_asked_again_from_the_same_note() -> None:
    checked, revisions = _sent_back()
    first = _answers(SIX_SENTENCES, FIVE_SENTENCES)
    items, _ = _build(
        (first, _providers()[1]),
        ("p01", "p02"),
        existing=checked,
        faithful_only=True,
        revisions=revisions,
    )
    assert [r.prompt for r in first.requests] == [first.requests[0].prompt] * 2
    assert NOTE in first.requests[0].prompt
    assert FIVE_SENTENCES in [item.answer for item in items]


@pytest.mark.parametrize(
    ("selected", "faithful_only"),
    [({PassageId("p02")}, True), (None, False)],
    ids=["with-a-selection", "with-the-other-items"],
)
def test_revisions_write_faithful_answers_alone_and_choose_their_own_passages(
    selected: set[PassageId] | None, faithful_only: bool
) -> None:
    checked, revisions = _sent_back()
    with pytest.raises(DataError, match="a revision writes only the faithful answers it names"):
        _build(
            passage_ids=("p01", "p02"),
            existing=checked,
            selected=selected,
            faithful_only=faithful_only,
            revisions=revisions,
        )


# Near-miss twins must differ from every other answer of their passage.


def _twin_prompts(provider: ScriptedProvider) -> list[str]:
    return [r.prompt for r in provider.requests if "<altered_answer>" in r.prompt]


def _in_use(prompt: str) -> str:
    return prompt.split("<rewordings_in_use>")[1].split("</rewordings_in_use>")[0]


def test_each_twin_prompt_lists_the_rewordings_already_in_use() -> None:
    first, second = _providers()
    _build((first, second))
    prompts = _twin_prompts(first)
    assert len(prompts) == 6
    assert "None yet." in _in_use(prompts[0])
    earlier = [twin_of(m) for m in SIX_MECHANISMS[:3]]
    assert all(answer in _in_use(prompts[3]) for answer in earlier)
    assert FAITHFUL_ANSWER not in _in_use(prompts[3])


def test_a_twin_identical_to_an_earlier_twin_stops_the_build() -> None:
    def reply(request: CompletionRequest) -> str:
        if "<altered_answer>" in request.prompt:
            return json.dumps({"answer": twin_of(SIX_MECHANISMS[0])})
        return generation_reply(request)

    with pytest.raises(GenerationError, match="identical"):
        _build((ScriptedProvider(reply), _providers()[1]))


def twins_in_question_order(items: list[Item]) -> list[Item]:
    """Near-miss twins ordered by their mechanism's place in the passage's question."""
    order = {twin_of(m): n for n, m in enumerate(SIX_MECHANISMS)}
    return sorted(_of(items, ItemKind.NEAR_MISS), key=lambda i: order[i.answer])


def _with_duplicate_twin() -> list[Item]:
    """A built passage whose second twin repeats the first twin's answer."""
    items, _ = _build()
    twins = twins_in_question_order(items)
    copy = twins[1].model_copy(update={"answer": twins[0].answer})
    return [copy if i.id == twins[1].id else i for i in items]


def _replace(
    items: list[Item], *providers: ScriptedProvider
) -> tuple[list[Item], list[list[Item]]]:
    saved: list[list[Item]] = []
    result = replace_duplicate_twins(
        passages=[make_passage()],
        questions=[make_question()],
        existing=items,
        generators=_generators(*providers),
        save=saved.append,
    )
    return result, saved


def test_replacing_duplicate_twins_regenerates_only_the_repeat() -> None:
    before = _with_duplicate_twin()
    fresh = FAITHFUL_ANSWER.replace("You must", "You are legally required to")
    first = ScriptedProvider(lambda _: json.dumps({"answer": fresh}), model_id="returned-a")
    second = ScriptedProvider(generation_reply)
    after, saved = _replace(before, first, second)
    assert (len(first.requests), len(second.requests)) == (1, 0)
    assert len(after) == ITEMS_PER_PASSAGE
    gone = {i.id for i in before} - {i.id for i in after}
    added = [i for i in after if i.id not in {b.id for b in before}]
    assert len(gone) == 1 and len(added) == 1
    replaced = next(i for i in before if i.id in gone)
    assert added[0].answer == fresh
    assert added[0].kind is ItemKind.NEAR_MISS
    assert added[0].paired_item == replaced.paired_item
    assert added[0].requested_model == replaced.requested_model == "generator-a"
    assert len({i.answer for i in after}) == ITEMS_PER_PASSAGE
    assert twin_of(SIX_MECHANISMS[0]) in _in_use(first.requests[0].prompt)
    assert saved == [after]


def test_replacing_refuses_a_reply_that_repeats_an_answer_in_use() -> None:
    before = _with_duplicate_twin()
    repeat = ScriptedProvider(lambda _: json.dumps({"answer": twin_of(SIX_MECHANISMS[0])}))
    with pytest.raises(GenerationError, match="identical"):
        _replace(before, repeat, _providers()[1])


def test_replacing_with_no_duplicates_makes_no_call() -> None:
    items, _ = _build()
    providers = _providers()
    after, saved = _replace(items, *providers)
    assert [p.requests for p in providers] == [[], []]
    assert after == items
    assert saved == []
