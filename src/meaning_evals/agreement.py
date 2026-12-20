"""agreement: how far the two annotators agree on the overlap, before any adjudication.

This is the reliability figure. Both annotators label the overlap subset blind, and Cohen's
kappa between them, on the yes/no verdict and on the sixteen-way label (a mechanism, or
none), is the headline, with a bootstrap interval (`PASSAGES.md` § Labelling). It is
computed and recorded before any disagreement is settled, and it stands as the reliability
figure once adjudication has changed the gold (`MIGRATION.md`; ADR 0008). A gold file
holding an adjudicated label is therefore refused.

Only the overlap enters the figures. The subset is recomputed from the items, as the import
recomputes it, and every label is checked against it: a label marked overlap outside it, an
overlap item without both annotators' labels, or an item labelled twice outside it stops
the command instead of quietly changing the denominator.

Mechanisms are compared on each annotator's first mechanism, which keeps the figure a
standard Cohen's kappa: a second mechanism records that no rule settled the choice, not a
second answer. The disagreements that a second mechanism would settle, where one annotator's
first mechanism is the other's second, are counted, so their share can be read beside the
kappa.

Beyond the headline the record carries raw agreement with exact intervals; the mechanism
kappa over the items both annotators call divergent, which separates whether anything
diverged from which mechanism; kappa within each register and each item kind; and each
mechanism against the rest. Every figure shares one set of item-level resamples (`metrics`),
so differences between them are paired, as in `scoring`.

Cost: F figures over n overlap items and R resamples take O(F * R * n) time and O(R * n)
space for the shared resamples.
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, Field

from meaning_evals.errors import DataError
from meaning_evals.metrics import (
    Interval,
    Resamples,
    Statistic,
    estimate,
    kappa,
    proportion,
    resample_weights,
)
from meaning_evals.schema import (
    GoldLabel,
    Item,
    ItemId,
    ItemKind,
    Mechanism,
    PassageId,
    Record,
    Register,
)

AgreementMetric = Literal["kappa", "observed_agreement"]
AgreementView = Literal["verdict", "label", "mechanism_when_both_diverge", "one_vs_rest"]
DIVERGES, DOES_NOT_DIVERGE, NO_MECHANISM, OTHER = "diverges", "does_not_diverge", "none", "other"
ANNOTATORS = 2


class AgreementFigure(Record):
    """One figure: a kappa or a raw agreement, overall or within one mechanism or stratum."""

    metric: AgreementMetric
    view: AgreementView
    value: float | None
    low: float | None
    high: float | None
    n: int
    interval: Interval
    mechanism: Mechanism | None = None
    source_register: Register | None = None
    kind: ItemKind | None = None


class DisagreementCounts(Record):
    """How the two annotators' labels differ, item by item; `first` is the first annotator."""

    items: int
    agree_on_label: int
    verdict_first_only: int
    verdict_second_only: int
    mechanism: int
    settled_by_second_mechanism: int


class AgreementSet(Record):
    """The agreement record: every figure, and the gold file it was computed from."""

    computed_at: AwareDatetime
    gold_file: str
    gold_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    annotators: tuple[str, str]
    overlap_items: int
    bootstrap_resamples: int
    bootstrap_seed: int
    figures: tuple[AgreementFigure, ...]
    disagreements: DisagreementCounts


@dataclass(frozen=True)
class LabelPair:
    """Both annotators' labels on one overlap item, the first annotator's first."""

    item: Item
    register: Register
    first: GoldLabel
    second: GoldLabel


@dataclass(frozen=True)
class _Key:
    metric: AgreementMetric
    view: AgreementView
    mechanism: Mechanism | None = None
    register: Register | None = None
    kind: ItemKind | None = None


Units = tuple[str | None, ...]


def _filed(
    items: Sequence[Item], gold: Sequence[GoldLabel], overlap_ids: frozenset[ItemId]
) -> tuple[dict[ItemId, dict[str, GoldLabel]], list[str]]:
    """Each item's labels by annotator, and every problem with how they are filed."""
    known = {item.id for item in items}
    by_item: dict[ItemId, dict[str, GoldLabel]] = defaultdict(dict)
    problems: list[str] = []
    for label in gold:
        if label.item_id not in known:
            problems.append(f"{label.item_id}: not in items.jsonl")
            continue
        if label.annotator in by_item[label.item_id]:
            problems.append(f"{label.item_id}: labelled twice by {label.annotator}")
            continue
        by_item[label.item_id][label.annotator] = label
        in_subset = label.item_id in overlap_ids
        if label.overlap and not in_subset:
            problems.append(f"{label.item_id}: marked overlap but outside the overlap subset")
        elif in_subset and not label.overlap:
            problems.append(f"{label.item_id}: in the overlap subset but not marked overlap")
    problems += [
        f"{item_id}: labelled twice outside the overlap"
        for item_id, labels in sorted(by_item.items())
        if item_id not in overlap_ids and len(labels) > 1
    ]
    if adjudicated := sum(1 for label in gold if label.adjudicated):
        problems.append(
            f"{adjudicated} label(s) marked adjudicated: agreement is computed before "
            "adjudication, from the labels as the annotators gave them"
        )
    return by_item, problems


def paired_labels(
    items: Sequence[Item],
    registers: Mapping[PassageId, Register],
    gold: Sequence[GoldLabel],
    overlap_ids: frozenset[ItemId],
) -> tuple[tuple[str, str], list[LabelPair]]:
    """The two annotators, and their labels paired on each overlap item, first annotator first.

    Raises `DataError` listing every problem with how the labels are filed: the checks are
    the ones `agreement` relies on, and adjudication picks its items from the same pairs.
    """
    by_item, problems = _filed(items, gold, overlap_ids)
    names = sorted({name for item_id in overlap_ids for name in by_item.get(item_id, {})})
    if len(names) != ANNOTATORS:
        found = ", ".join(names) or "none"
        problems.append(f"the overlap must be labelled by exactly two annotators; found {found}")
    else:
        for item_id in sorted(overlap_ids):
            given = sorted(by_item.get(item_id, {}))
            if given != names:
                problems.append(f"{item_id}: labelled by {', '.join(given) or 'neither'} only")
    known = {item.id: item for item in items}
    passages = {known[item_id].passage_id for item_id in overlap_ids if item_id in known}
    problems += [f"passage {p}: no register" for p in sorted(passages - registers.keys())]
    if problems:
        listed = "\n".join(f"- {problem}" for problem in problems)
        raise DataError(
            f"the gold labels cannot give an agreement figure: {len(problems)} problem(s):\n"
            f"{listed}"
        )
    first, second = names
    pairs = [
        LabelPair(
            item=known[item_id],
            register=registers[known[item_id].passage_id],
            first=by_item[item_id][first],
            second=by_item[item_id][second],
        )
        for item_id in sorted(overlap_ids)
    ]
    return (first, second), pairs


def _verdict(label: GoldLabel) -> str:
    return DIVERGES if label.diverges else DOES_NOT_DIVERGE


def _category(label: GoldLabel) -> str:
    """The sixteen-way label: the first mechanism, or none."""
    return label.mechanism.value if label.mechanism else NO_MECHANISM


def _masked(values: Sequence[str], keep: Sequence[bool]) -> Units:
    return tuple(v if k else None for v, k in zip(values, keep, strict=True))


def _one_vs_rest(values: Sequence[str], mechanism: Mechanism) -> Units:
    return tuple(mechanism.value if v == mechanism.value else OTHER for v in values)


def _kappa_and_agreement(
    view: AgreementView, first: Sequence[str], second: Sequence[str], keep: Sequence[bool]
) -> list[tuple[_Key, Statistic]]:
    """Kappa and raw agreement between the annotators, on the units `keep` marks."""
    counted = [i for i, k in enumerate(keep) if k]
    agreed = [i for i in counted if first[i] == second[i]]
    return [
        (_Key("kappa", view), kappa(_masked(first, keep), _masked(second, keep))),
        (_Key("observed_agreement", view), proportion(agreed, counted)),
    ]


def _within(
    first: tuple[Sequence[str], Sequence[str]],
    second: tuple[Sequence[str], Sequence[str]],
    keep: Sequence[bool],
    register: Register | None = None,
    kind: ItemKind | None = None,
) -> list[tuple[_Key, Statistic]]:
    """The verdict and label kappas on one stratum; each argument pairs (verdicts, labels)."""
    views: tuple[AgreementView, AgreementView] = ("verdict", "label")
    return [
        (
            _Key("kappa", view, register=register, kind=kind),
            kappa(_masked(first[index], keep), _masked(second[index], keep)),
        )
        for index, view in enumerate(views)
    ]


def _statistics(pairs: Sequence[LabelPair]) -> list[tuple[_Key, Statistic]]:
    first = ([_verdict(p.first) for p in pairs], [_category(p.first) for p in pairs])
    second = ([_verdict(p.second) for p in pairs], [_category(p.second) for p in pairs])
    everyone = [True] * len(pairs)
    both_diverge = [p.first.diverges and p.second.diverges for p in pairs]
    specs = [
        *_kappa_and_agreement("verdict", first[0], second[0], everyone),
        *_kappa_and_agreement("label", first[1], second[1], everyone),
        *_kappa_and_agreement("mechanism_when_both_diverge", first[1], second[1], both_diverge),
    ]
    specs += [
        (
            _Key("kappa", "one_vs_rest", mechanism=mechanism),
            kappa(_one_vs_rest(first[1], mechanism), _one_vs_rest(second[1], mechanism)),
        )
        for mechanism in Mechanism
    ]
    for register in (r for r in Register if any(p.register is r for p in pairs)):
        keep = [p.register is register for p in pairs]
        specs += _within(first, second, keep, register=register)
    for kind in (k for k in ItemKind if any(p.item.kind is k for p in pairs)):
        keep = [p.item.kind is kind for p in pairs]
        specs += _within(first, second, keep, kind=kind)
    return specs


def _figures(pairs: Sequence[LabelPair], resamples: int, seed: int) -> tuple[AgreementFigure, ...]:
    # A seeded generator for statistical resampling, not for anything security-bearing.
    draws = Resamples(resample_weights(len(pairs), resamples, random.Random(seed)))  # noqa: S311
    figures = []
    for key, statistic in _statistics(pairs):
        result = estimate(statistic, len(pairs), draws)
        figures.append(
            AgreementFigure(
                metric=key.metric,
                view=key.view,
                value=result.value,
                low=result.low,
                high=result.high,
                n=result.n,
                interval=result.interval,
                mechanism=key.mechanism,
                source_register=key.register,
                kind=key.kind,
            )
        )
    return tuple(figures)


def _settled_by_second(pair: LabelPair) -> bool:
    """Whether one annotator's first mechanism is the other's second."""
    first, second = pair.first, pair.second
    return first.mechanism == second.second_mechanism or second.mechanism == first.second_mechanism


def _disagreements(pairs: Sequence[LabelPair]) -> DisagreementCounts:
    mechanism = [
        p
        for p in pairs
        if p.first.diverges and p.second.diverges and p.first.mechanism != p.second.mechanism
    ]
    return DisagreementCounts(
        items=len(pairs),
        agree_on_label=sum(1 for p in pairs if _category(p.first) == _category(p.second)),
        verdict_first_only=sum(1 for p in pairs if p.first.diverges and not p.second.diverges),
        verdict_second_only=sum(1 for p in pairs if p.second.diverges and not p.first.diverges),
        mechanism=len(mechanism),
        settled_by_second_mechanism=sum(1 for p in mechanism if _settled_by_second(p)),
    )


def agreement(
    items: Sequence[Item],
    registers: Mapping[PassageId, Register],
    gold: Sequence[GoldLabel],
    overlap_ids: frozenset[ItemId],
    *,
    resamples: int,
    seed: int,
    now: Callable[[], datetime],
    gold_file: str,
    gold_sha256: str,
) -> AgreementSet:
    """The two annotators' agreement on `overlap_ids`, from `gold` read from `gold_file`.

    `registers` maps passage id to register. `overlap_ids` is the subset both annotators
    label, recomputed from the items. Raises `DataError` listing every problem with how the
    labels are filed.
    """
    annotators, pairs = paired_labels(items, registers, gold, overlap_ids)
    return AgreementSet(
        computed_at=now(),
        gold_file=gold_file,
        gold_sha256=gold_sha256,
        annotators=annotators,
        overlap_items=len(pairs),
        bootstrap_resamples=resamples,
        bootstrap_seed=seed,
        figures=_figures(pairs, resamples, seed),
        disagreements=_disagreements(pairs),
    )
