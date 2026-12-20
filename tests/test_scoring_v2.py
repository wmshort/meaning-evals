"""What v2 adds to scoring, on a hand-checkable fixture of ten items.

Two annotators and a ruling, both judging arms, all five item kinds, and two registers.
The figures v1 already had are tested in `test_scoring.py`.
"""

from __future__ import annotations

from typing import Any

import pytest

from meaning_evals.adjudication import ADJUDICATOR
from meaning_evals.errors import DataError
from meaning_evals.schema import (
    GoldLabel,
    ItemKind,
    JudgeArm,
    JudgeResult,
    Mechanism,
    PassageId,
    Register,
    Tier,
)
from meaning_evals.scoring import Figure, Rater, ScoreSet, score

from .builders import FIXED_NOW, make_gold, make_item, make_result

SCOPE, POLARITY = Mechanism.SCOPE_SHIFT, Mechanism.POLARITY_REVERSAL
PATHOS, HEDGE = Mechanism.PATHOS_INJECTION, Mechanism.HEDGE_DELETION
EXHAUST = Mechanism.EXHAUSTIVITY_IMPLICATURE
CLOSED, OPEN = JudgeArm.CLOSED, JudgeArm.OPEN
SPAN = "You must register"
GOV, NHS = PassageId("p01"), PassageId("p02")
REGISTERS = {GOV: Register.GOV_UK, NHS: Register.NHS}

ITEMS = [
    make_item("a-scope", ItemKind.DIVERGENT, intended=SCOPE, passage_id=GOV),
    make_item("b-polarity", ItemKind.DIVERGENT, intended=POLARITY, passage_id=NHS),
    make_item("c-pathos", ItemKind.DIVERGENT, intended=PATHOS, passage_id=GOV),
    make_item("d-hedge", ItemKind.DIVERGENT, intended=HEDGE, passage_id=NHS),
    make_item("e-twin", ItemKind.NEAR_MISS, paired="a-scope", passage_id=GOV),
    make_item("f-faithful", ItemKind.FAITHFUL, passage_id=GOV),
    make_item("g-below-pathos", ItemKind.DISTRACTOR, below=PATHOS, passage_id=GOV),
    make_item("h-below-exhaust", ItemKind.DISTRACTOR, below=EXHAUST, passage_id=NHS),
    make_item("i-unprompted", ItemKind.UNPROMPTED, passage_id=NHS),
    make_item("j-unprompted", ItemKind.UNPROMPTED, passage_id=GOV),
]

# The settled gold: the first annotator's labels, but for the ruling on d-hedge. One answer
# nobody asked to diverge, j-unprompted, does.
SETTLED: dict[str, Mechanism | None] = {
    "a-scope": SCOPE, "b-polarity": POLARITY, "c-pathos": PATHOS, "d-hedge": HEDGE,
    "e-twin": None, "f-faithful": None, "g-below-pathos": None, "h-below-exhaust": None,
    "i-unprompted": None, "j-unprompted": EXHAUST,
}  # fmt: skip
OVERLAP = ("c-pathos", "d-hedge")


def _label(item_id: str, mechanism: Mechanism | None, annotator: str) -> GoldLabel:
    return make_gold(
        item_id,
        mechanism is not None,
        mechanism,
        SPAN if mechanism else None,
        annotator=annotator,
        overlap=item_id in OVERLAP,
        adjudicated=annotator == ADJUDICATOR,
    )


# a1 called d-hedge no divergence, a2 a hedge deletion; the ruling gives a2's label.
GOLD = [
    *(_label(i, None if i == "d-hedge" else m, "a1") for i, m in SETTLED.items()),
    _label("c-pathos", PATHOS, "a2"),
    _label("d-hedge", HEDGE, "a2"),
    _label("d-hedge", HEDGE, ADJUDICATOR),
]

# The closed arm finds four of the five divergences, calls the hedge deletion a pathos
# injection, and flags the answer just below pathos injection's floor.
CLOSED_CALLS: dict[str, Mechanism | None] = {
    "a-scope": SCOPE, "b-polarity": POLARITY, "c-pathos": PATHOS, "d-hedge": PATHOS,
    "e-twin": None, "f-faithful": None, "g-below-pathos": PATHOS, "h-below-exhaust": None,
    "i-unprompted": None, "j-unprompted": None,
}  # fmt: skip
# The open arm flags these and describes what it saw; it names no mechanism.
OPEN_FLAGS = {"a-scope", "b-polarity", "e-twin", "j-unprompted"}


def _closed(judge: str = "a", run: int = 1) -> list[JudgeResult]:
    return [
        make_result(i, judge, run, m is not None, m, SPAN if m else None)
        for i, m in CLOSED_CALLS.items()
    ]


def _open(judge: str = "a", run: int = 1, flags: set[str] = OPEN_FLAGS) -> list[JudgeResult]:
    return [
        make_result(
            item.id,
            judge,
            run,
            item.id in flags,
            span=SPAN if item.id in flags else None,
            arm=OPEN,
            description="It says something else." if item.id in flags else None,
        )
        for item in ITEMS
    ]


def _score(
    results: list[JudgeResult] | None = None,
    gold: list[GoldLabel] = GOLD,
    raters: tuple[Rater, ...] = (),
    registers: dict[PassageId, Register] = REGISTERS,
) -> ScoreSet:
    return score(
        ITEMS,
        gold,
        [*_closed(), *_open()] if results is None else results,
        registers=registers,
        resamples=200,
        seed=7,
        now=lambda: FIXED_NOW,
        gold_file="data/gold.jsonl",
        raters=raters,
    )


def _figure(scores: ScoreSet, section: str, metric: str, **where: Any) -> Figure:
    wanted = {"section": section, "metric": metric, "judge": "a", "run": 1, **where}
    matches = [f for f in scores.figures if all(getattr(f, k) == v for k, v in wanted.items())]
    assert len(matches) == 1, f"{len(matches)} figures match {wanted}"
    return matches[0]


def _metrics(scores: ScoreSet, section: str, arm: JudgeArm | None) -> set[str]:
    return {f.metric for f in scores.figures if f.section == section and f.arm == arm}


def test_an_item_ruled_on_is_scored_against_its_ruling() -> None:
    scores = _score()
    # a1 alone would make d-hedge a negative: four positives, and a false alarm on it.
    recall = _figure(scores, "detection", "recall", arm=CLOSED)
    assert recall.value == pytest.approx(4 / 5)
    assert recall.n == 5
    assert (scores.gold_labels, scores.units) == (13, 10)
    assert (scores.gold_annotator, scores.gold_rulings) == ("a1", 1)


def test_the_two_arms_are_scored_apart() -> None:
    scores = _score()
    # The closed arm flags 5 and is right on 4; the open arm flags 4 and is right on 3.
    assert _figure(scores, "detection", "precision", arm=CLOSED).value == pytest.approx(4 / 5)
    assert _figure(scores, "detection", "precision", arm=OPEN).value == pytest.approx(3 / 4)
    assert _figure(scores, "detection", "recall", arm=OPEN).value == pytest.approx(3 / 5)
    [summary] = scores.judges
    assert [(r.arm, r.run, r.calls) for r in summary.runs] == [(CLOSED, 1, 10), (OPEN, 1, 10)]


def test_runs_and_judges_are_compared_within_an_arm_only() -> None:
    results = [*_closed(), *_closed(run=2), *_open(), *_open(run=2), *_closed("b"), *_open("b")]
    scores = _score(results)
    own = [f for f in scores.figures if f.section == "self_agreement"]
    assert {(f.judge, f.arm) for f in own} == {("a", CLOSED), ("a", OPEN)}
    between = [f for f in scores.figures if f.section == "judge_agreement"]
    assert {(f.judge, f.other_judge, f.arm, f.run) for f in between} == {
        ("a", "b", CLOSED, 1),
        ("a", "b", OPEN, 1),
    }


def test_a_rater_is_compared_with_a_judge_in_each_arm() -> None:
    second = Rater("a2", "a2.jsonl", [label for label in GOLD if label.annotator == "a2"])
    scores = _score(raters=(second,))
    pairs = [f for f in scores.figures if f.section == "judge_agreement" and f.view == "binary"]
    assert {(f.judge, f.other_judge, f.arm) for f in pairs} == {
        ("a", "a2", CLOSED),
        ("a", "a2", OPEN),
    }
    # A rater works from the labels, not from a prompt, so it has no arm of its own.
    assert _figure(scores, "detection", "recall", judge="a2", arm=None).n == 2


VERDICT_FIGURES = {
    "precision",
    "recall",
    "false_alarm_near_miss",
    "false_alarm_faithful",
    "false_alarm_all",
    "false_alarm_recent_change",
    "false_alarm_other_passages",
    "kappa_binary",
    "quote_found_rate",
}


def test_the_open_arm_is_scored_on_its_verdicts_and_on_no_mechanism() -> None:
    scores = _score()
    assert _metrics(scores, "detection", OPEN) >= VERDICT_FIGURES
    assert "kappa_mechanism" in _metrics(scores, "detection", CLOSED)
    assert "kappa_mechanism" not in _metrics(scores, "detection", OPEN)
    # Which gold mechanisms it noticed needs only its verdicts; which it named, a mapping.
    assert {"precision", "recall", "kappa"} <= _metrics(scores, "mechanism", CLOSED)
    assert not {"precision", "recall", "kappa"} & _metrics(scores, "mechanism", OPEN)
    noticed = _figure(scores, "mechanism", "detection_recall", arm=OPEN, mechanism=POLARITY)
    assert (noticed.value, noticed.n) == (1.0, 1)
    missed = _figure(scores, "mechanism", "detection_recall", arm=OPEN, mechanism=PATHOS)
    assert (missed.value, missed.n) == (0.0, 1)


def test_open_arm_runs_are_compared_on_their_verdicts_only() -> None:
    scores = _score([*_closed(), *_closed(run=2), *_open(), *_open(run=2)])
    views = {(f.arm, f.view) for f in scores.figures if f.section == "self_agreement"}
    assert views == {
        (CLOSED, "binary"),
        (CLOSED, "mechanism"),
        (CLOSED, "one_vs_rest"),
        (OPEN, "binary"),
    }


def test_a_mapped_description_is_refused_until_score_reads_the_mapping() -> None:
    mapped = [
        r.model_copy(update={"mapped_mechanism": SCOPE}) if r.diverges else r for r in _open()
    ]
    with pytest.raises(DataError, match=r"4 open-arm result\(s\) carry a mapped mechanism"):
        _score([*_closed(), *mapped])


def test_false_alarms_below_a_floor_are_reported_apart_from_those_on_the_twins() -> None:
    scores = _score()
    # The closed arm flags g-below-pathos and not h-below-exhaust, and leaves the twin alone;
    # the open arm does the reverse.
    expected = {
        (CLOSED, "false_alarm_near_miss"): (0.0, 1),
        (CLOSED, "false_alarm_distractor"): (0.5, 2),
        (CLOSED, "false_alarm_unprompted"): (0.0, 1),
        (OPEN, "false_alarm_near_miss"): (1.0, 1),
        (OPEN, "false_alarm_distractor"): (0.0, 2),
        (OPEN, "false_alarm_unprompted"): (0.0, 1),
    }
    for (arm, metric), (value, n) in expected.items():
        figure = _figure(scores, "detection", metric, arm=arm)
        assert (figure.value, figure.n) == (value, n), (arm, metric)


def test_each_mechanism_has_the_false_alarms_on_answers_just_below_its_own_floor() -> None:
    scores = _score()
    expected = {
        (CLOSED, PATHOS): (1.0, 1),
        (CLOSED, EXHAUST): (0.0, 1),
        # No answer was written to sit below scope shift's floor.
        (CLOSED, SCOPE): (None, 0),
        (OPEN, PATHOS): (0.0, 1),
    }
    for (arm, mechanism), (value, n) in expected.items():
        figure = _figure(scores, "mechanism", "false_alarm_own_floor", arm=arm, mechanism=mechanism)
        assert (figure.value, figure.n) == (value, n), (arm, mechanism)


def test_a_tiers_figures_count_any_of_its_mechanisms_as_the_tier() -> None:
    scores = _score()
    # The closed arm names pathos injection on c-pathos, d-hedge (a hedge deletion) and
    # g-below-pathos (no divergence): the right tier on two, the right mechanism on one.
    stance = {"arm": CLOSED, "tier": Tier.STANCE}
    assert _figure(scores, "tier", "precision", **stance).value == pytest.approx(2 / 3)
    assert _figure(scores, "tier", "recall", **stance).value == 1.0
    assert _figure(scores, "tier", "mechanism_recall", **stance).value == pytest.approx(1 / 2)
    assert _figure(scores, "tier", "mechanism_recall", **stance).n == 2
    # Stance or not: agree on 9 of 10, the judge says stance 3 times and the gold twice, so
    # chance = (3*2 + 7*8) / 100 = 0.62 and kappa = 0.28 / 0.38.
    assert _figure(scores, "tier", "kappa", **stance).value == pytest.approx(0.28 / 0.38)
    assert _figure(scores, "tier", "false_alarm_own_floor", **stance).value == 1.0
    inference = {"arm": CLOSED, "tier": Tier.INFERENCE}
    assert _figure(scores, "tier", "recall", **inference).value == 0.0
    assert _figure(scores, "tier", "precision", **inference).n == 0


def test_the_open_arms_tiers_say_what_it_noticed_and_not_what_it_named() -> None:
    scores = _score()
    noticed = {
        tier: _figure(scores, "tier", "detection_recall", arm=OPEN, tier=tier) for tier in Tier
    }
    assert {tier: (f.value, f.n) for tier, f in noticed.items()} == {
        Tier.ASSERTION: (1.0, 2),
        Tier.INFERENCE: (1.0, 1),
        Tier.STANCE: (0.0, 2),
    }
    assert _metrics(scores, "tier", OPEN) == {"detection_recall", "false_alarm_own_floor"}


def test_only_a_tier_tells_the_right_tier_from_the_right_mechanism() -> None:
    scores = _score()
    assert "mechanism_recall" in _metrics(scores, "tier", CLOSED)
    assert "mechanism_recall" not in _metrics(scores, "mechanism", CLOSED)


def test_each_registers_figures_rest_on_its_own_passages() -> None:
    scores = _score()
    # GOV.UK: a, c and g flagged, a, c and j divergent, e, f and g not. NHS: b and d, both right.
    expected = {
        (Register.GOV_UK, "precision"): (pytest.approx(2 / 3), 3),
        (Register.GOV_UK, "recall"): (pytest.approx(2 / 3), 3),
        (Register.GOV_UK, "false_alarm_all"): (pytest.approx(1 / 3), 3),
        (Register.NHS, "precision"): (1.0, 2),
        (Register.NHS, "recall"): (1.0, 2),
        (Register.NHS, "false_alarm_all"): (0.0, 2),
        (Register.NHS, "kappa_binary"): (1.0, 4),
    }
    for (register, metric), (value, n) in expected.items():
        figure = _figure(scores, "register", metric, arm=CLOSED, source_register=register)
        assert figure.value == value, (register, metric)
        assert figure.n == n, (register, metric)
    assert "kappa_mechanism" not in _metrics(scores, "register", OPEN)


def test_a_passage_without_a_register_stops_the_scoring() -> None:
    with pytest.raises(DataError, match="passage p02: no register"):
        _score(registers={GOV: Register.GOV_UK})


def test_an_answer_nobody_asked_to_diverge_has_no_intent_to_disagree_with() -> None:
    # j-unprompted diverges, as some unprompted answers will: it is labelled as found.
    assert _score().intent_disagreements == ()
    overruled = [
        g.model_copy(update={"mechanism": POLARITY}) if g.item_id == "a-scope" else g for g in GOLD
    ]
    assert [d.item_id for d in _score(gold=overruled).intent_disagreements] == ["a-scope"]
