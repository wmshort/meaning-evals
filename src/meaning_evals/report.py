"""report: the scores as Markdown tables, every figure with its interval and its n.

Each judge is labelled with the model ids its responses reported, not the ids requested;
each rater with the file its labels came from. The two judging arms have rows of their own in
every table, and a figure an arm cannot have leaves an empty cell.

What the open arm's descriptions say has a section of its own, once they are mapped onto
mechanisms and the expert has checked a sample: how far the two agree, then the figures that
agreement allows (`naming`; ADR 0011).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence

from meaning_evals.metrics import Estimate
from meaning_evals.naming import GROUPS, Level, Metric, Naming
from meaning_evals.schema import MECHANISM_TEXT, JudgeArm, Mechanism, Register, Tier
from meaning_evals.scoring import AGREEMENT_METRICS, RATER_RUN, Figure, ScoreSet, Section

DETECTION_COLUMNS = (
    ("precision", "Precision"),
    ("recall", "Recall"),
    ("false_alarm_near_miss", "False alarms: near-miss twins"),
    ("false_alarm_faithful", "False alarms: faithful answers"),
    ("false_alarm_distractor", "False alarms: just below a floor"),
    ("false_alarm_unprompted", "False alarms: unprompted answers"),
    ("false_alarm_all", "False alarms: all non-divergent"),
    ("false_alarm_recent_change", "False alarms: recently changed guidance"),
    ("false_alarm_other_passages", "False alarms: other guidance"),
    ("kappa_binary", "κ, diverges or not"),
    ("kappa_mechanism", "κ, mechanism"),
    ("quote_found_rate", "Quote found"),
)
MECHANISM_COLUMNS = (
    ("precision", "Precision"),
    ("recall", "Recall"),
    ("detection_recall", "Detected, any mechanism"),
    ("false_alarm_near_miss", "False alarms: near-miss twins"),
    ("false_alarm_faithful", "False alarms: faithful answers"),
    ("false_alarm_own_floor", "False alarms: just below its floor"),
    ("false_alarm_all", "False alarms: all non-divergent"),
    ("kappa", "κ, this mechanism or not"),
    ("quote_found_rate", "Quote found"),
)
TIER_COLUMNS = (
    ("precision", "Precision"),
    ("detection_recall", "Detected, any mechanism"),
    ("recall", "Named the tier"),
    ("mechanism_recall", "Named the mechanism"),
    ("false_alarm_near_miss", "False alarms: near-miss twins"),
    ("false_alarm_own_floor", "False alarms: just below its floors"),
    ("false_alarm_all", "False alarms: all non-divergent"),
    ("kappa", "κ, this tier or not"),
)
REGISTER_HEADINGS = {Register.GOV_UK: "GOV.UK", Register.NHS: "NHS website"}
OPEN_ARM_NOTE = (
    "The closed arm gives the judge the mechanisms and asks it to name one; the open arm "
    "withholds them and asks for a description in the judge's own words. The descriptions "
    "are not mapped onto mechanisms here, so an open-arm row carries only the figures its "
    "verdicts give, and its other cells are empty. An item recorded with two mechanisms "
    "counts under its first in the open arm."
)
NAMING_HEADING = "What the judges described without the list"
NAMING_COLUMNS: tuple[tuple[Metric, str], ...] = (
    ("right_mechanism", "The right mechanism"),
    ("right_group", "The right group"),
    ("none_fits", "No mechanism fits"),
)
LEVEL_NOTE: dict[Level, str] = {
    "mechanism": "κ over the mechanisms reaches 0.80, the agreement asked for before the "
    "descriptions were mapped, so the figures are given by mechanism.",
    "group": "κ over the mechanisms falls short of 0.80, the agreement asked for before the "
    "descriptions were mapped, and κ over the tiers reaches it. The figures therefore say only "
    "whether a description belongs to the right group, explicit or misleading.",
    "none": "Over all the descriptions, neither κ reaches 0.80, the agreement asked for before "
    "they were mapped, so nothing more is reported from the mapping.",
}
BELOW_FLOOR_NOTE = (
    "`Just below its floor` counts the judge's flags, on any mechanism, over the answers "
    "written to approach this one without reaching its materiality floor."
)
# The mechanism view's labels: every mechanism in the inventory, and "none".
VIEW_NAMES = {"binary": "diverges or not", "mechanism": f"mechanism ({len(Mechanism) + 1} labels)"}
DIFFERENCE_NOTE = (
    "Difference is the agreement between the two raters minus the mean of their agreements "
    "with the expert, on the same items and resamples. A positive difference means they agree "
    "with each other more than with the expert."
)


def format_cell(figure: Figure | Estimate) -> str:
    if figure.value is None:
        return f"n/a n={figure.n}"
    if figure.low is None or figure.high is None:
        return f"{figure.value:.2f} [no interval] n={figure.n}"
    return f"{figure.value:.2f} [{figure.low:.2f}, {figure.high:.2f}] n={figure.n}"


def _table(header: Sequence[str], rows: Iterable[Sequence[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return lines


def _lookup(figures: Iterable[Figure]) -> dict[tuple[object, ...], Figure]:
    return {
        (
            *(f.section, f.judge, f.arm, f.run, f.other_judge),
            *(f.source_register, f.tier, f.mechanism, f.view, f.metric),
        ): f
        for f in figures
    }


def _arm_name(arm: JudgeArm | None) -> str:
    """The arm as a row shows it; a rater has none."""
    return "" if arm is None else arm.value


def _provenance(scores: ScoreSet) -> list[str]:
    rows = []
    for summary in scores.judges:
        for run in summary.runs:
            rows.append(
                [
                    summary.judge,
                    ", ".join(summary.requested_models),
                    ", ".join(summary.returned_model_ids),
                    ", ".join("not set" if t is None else str(t) for t in summary.temperatures),
                    ", ".join("not set" if e is None else e for e in summary.efforts),
                    _arm_name(run.arm),
                    str(run.run),
                    str(run.calls),
                    str(run.malformed),
                ]
            )
    header = [
        "Judge",
        "Requested model",
        "Model id reported by the responses",
        "Temperature",
        "Effort",
        "Arm",
        "Run",
        "Calls",
        "Malformed",
    ]
    return ["## Judges and the models their responses reported", "", *_table(header, rows)]


def _raters(scores: ScoreSet) -> list[str]:
    if not scores.raters:
        return []
    rows = [[r.rater, r.source, str(r.units), str(RATER_RUN)] for r in scores.raters]
    note = (
        "Labels in the gold format, scored against the gold labels as one more rater with a "
        "single run. Labels counts the scored items each rater labelled."
    )
    return [
        "",
        "## Other raters",
        "",
        note,
        "",
        *_table(["Rater", "Labels from", "Labels", "Run"], rows),
    ]


def _judge_label(scores: ScoreSet) -> dict[str, str]:
    labels = {s.judge: f"{s.judge} ({', '.join(s.returned_model_ids)})" for s in scores.judges}
    labels.update({r.rater: f"{r.rater} (labels from {r.source})" for r in scores.raters})
    return labels


def _run_rows(
    scores: ScoreSet,
    section: Section,
    columns: Sequence[tuple[str, str]],
    *,
    register: Register | None = None,
    tier: Tier | None = None,
    mechanism: Mechanism | None = None,
) -> list[str]:
    """One row for each run of each arm, on one register, tier or mechanism, or on all."""
    figures, labels = _lookup(scores.figures), _judge_label(scores)
    view = "one_vs_rest" if mechanism is not None else None
    made = {(f.judge, f.arm, f.run) for f in scores.figures if f.section == section}
    rows = []
    for judge, arm, run in sorted(made, key=lambda row: (row[0], _arm_name(row[1]), row[2])):
        cells = [
            figures.get((section, judge, arm, run, None, register, tier, mechanism, view, metric))
            for metric, _ in columns
        ]
        row = [labels.get(judge, judge), _arm_name(arm), str(run)]
        rows.append(row + [format_cell(c) if c else "" for c in cells])
    return _table(["Judge (reported model)", "Arm", "Run", *(title for _, title in columns)], rows)


def _view_name(view: str | None, mechanism: Mechanism | None) -> str:
    if mechanism is not None:
        return f"{MECHANISM_TEXT[mechanism].label} or not"
    return VIEW_NAMES.get(view or "", view or "")


def _agreement(
    scores: ScoreSet, section: Section, heading: str, metric_titles: Sequence[str]
) -> list[str]:
    chosen = [f for f in scores.figures if f.section == section]
    figures, labels = _lookup(chosen), _judge_label(scores)
    groups = sorted({(f.judge, f.other_judge, f.arm, f.run) for f in chosen}, key=repr)
    views = list(dict.fromkeys((f.view, f.mechanism) for f in chosen))
    metrics = AGREEMENT_METRICS[section]
    rows = []
    for judge, other, arm, run in groups:
        for view, mechanism in views:
            name = labels.get(judge, judge) + (f" / {labels.get(other, other)}" if other else "")
            where = (section, judge, arm, run, other, None, None, mechanism, view)
            cells = [figures.get((*where, m)) for m in metrics]
            if not any(cells):
                continue
            row = [name, _arm_name(arm), "" if run is None else str(run)]
            row.append(_view_name(view, mechanism))
            rows.append(row + [format_cell(c) if c else "" for c in cells])
    if not rows:
        return [heading, "", "No pairs of runs to compare."]
    header = ["Judges", "Arm", "Run", "Labels compared", *metric_titles]
    return [heading, "", DIFFERENCE_NOTE, "", *_table(header, rows)]


def _disagreements(scores: ScoreSet) -> list[str]:
    heading = ["## Where the expert and the generation intent disagree", ""]
    if not scores.intent_disagreements:
        return [*heading, "None: every labelled item's gold label matches its generation intent."]
    rows = [
        [
            d.item_id,
            d.kind.value,
            d.intended_mechanism.value if d.intended_mechanism else "none",
            "yes" if d.gold_diverges else "no",
            " or ".join(m.value for m in (d.gold_mechanism, d.gold_second_mechanism) if m)
            or "none",
        ]
        for d in scores.intent_disagreements
    ]
    header = ["Item", "Built as", "Intended mechanism", "Expert: diverges", "Expert: mechanism"]
    note = "The expert's label stands in every figure above."
    return [*heading, note, "", *_table(header, rows)]


def _adjudication(scores: ScoreSet) -> list[str]:
    lines = [
        "## Labels sent to adjudication",
        "",
        "Where no rule settled which of two mechanisms fits, the expert recorded both, and a "
        "judge naming either is counted right, against the one it named.",
        "",
    ]
    if scores.mechanism_pairs:
        rows = [
            [MECHANISM_TEXT[p.first].label, MECHANISM_TEXT[p.second].label, str(p.labels)]
            for p in scores.mechanism_pairs
        ]
        lines += _table(["Mechanism", "Recorded with", "Labels"], rows)
    else:
        lines += ["No label records two mechanisms."]
    lines += [""]
    if any(count.extensions for count in scores.extensions):
        rows = [
            [MECHANISM_TEXT[c.mechanism].label, str(c.labels), str(c.extensions)]
            for c in scores.extensions
            if c.labels
        ]
        note = "An extension rests on the guidance being silent, not on something it says."
        lines += [note, "", *_table(["Mechanism", "Divergent labels", "Extensions"], rows)]
    else:
        lines += ["No label is an extension."]
    return lines


def _gold_reading(scores: ScoreSet) -> list[str]:
    """Whose label each item is scored against; silent on a score set that did not record it."""
    if not scores.gold_annotator:
        return []
    annotator = f"`{scores.gold_annotator}`'s label"
    if not scores.gold_rulings:
        return ["", f"There are no rulings: the gold is {annotator}s."]
    ruled = f"{scores.gold_rulings} of {scores.units} items"
    return [
        "",
        "Where the annotators disagreed, the item was ruled on. An item's gold label is its "
        f"ruling where there is one ({ruled}) and {annotator} elsewhere.",
    ]


def _preamble(scores: ScoreSet) -> list[str]:
    lines = [
        "# meaning-evals results",
        "",
        f"Scored {scores.scored_at.isoformat()} on {scores.units} items with a gold label "
        f"({scores.items} items built, {scores.gold_labels} gold labels), against the gold "
        f"labels in `{scores.gold_file}`.",
        *_gold_reading(scores),
        "",
        "Each cell reads `estimate [low, high] n=N`, where N is the number of items the "
        "figure is computed on. A proportion (precision, recall, a false-alarm or quote "
        "rate) carries an exact Clopper-Pearson interval; κ and the agreement differences "
        "carry a percentile bootstrap interval over items "
        f"({scores.bootstrap_resamples} resamples, seed {scores.bootstrap_seed}). Both are "
        "95% intervals. `n/a` marks a figure that is undefined at that N. Malformed judge "
        "responses are counted, not scored.",
    ]
    excluded = (
        scores.excluded_gold_labels,
        scores.excluded_judge_results,
        scores.unlabelled_judge_results,
    )
    if any(excluded):
        lines += [
            "",
            f"Left out: {excluded[0]} gold labels and {excluded[1]} judge results for items "
            f"no longer built, and {excluded[2]} judge results for items without a gold label.",
        ]
    return lines


def _naming_by_group(naming: Naming, labels: Mapping[str, str]) -> list[str]:
    """Of the divergences each run found in each group, what it named or described."""
    figures = {
        (f.group, f.judge, f.arm, f.run, f.metric): f for f in naming.figures if f.mechanism is None
    }
    made = sorted({key[1:4] for key in figures})
    columns = [(m, title) for m, title in NAMING_COLUMNS if any(m == key[4] for key in figures)]
    lines = []
    for group in GROUPS:
        rows = []
        for judge, arm, run in made:
            found = [figures.get((group, judge, arm, run, metric)) for metric, _ in columns]
            cells = [format_cell(f.share) if f else "" for f in found]
            rows.append([labels.get(judge, judge), arm.value, str(run), *cells])
        header = ["Judge (reported model)", "Arm", "Run", *(title for _, title in columns)]
        lines += [f"### {group.capitalize()} divergences found", "", *_table(header, rows), ""]
    return lines


def _naming_by_mechanism(naming: Naming) -> list[str]:
    """How often each mechanism's divergences, once found, were named or described as it."""
    found: dict[tuple[Mechanism, str, JudgeArm], list[int]] = {}
    for figure in naming.figures:
        if figure.mechanism is not None and figure.metric == "right_mechanism":
            cell = found.setdefault((figure.mechanism, figure.judge, figure.arm), [0, 0])
            cell[0], cell[1] = cell[0] + figure.count, cell[1] + figure.share.n
    if not found:
        return []
    columns = sorted({(judge, arm) for _, judge, arm in found})
    rows = []
    for mechanism in Mechanism:
        cells = [found.get((mechanism, *column), [0, 0]) for column in columns]
        rows.append([MECHANISM_TEXT[mechanism].label, *(f"{k} of {n}" for k, n in cells)])
    note = "Each cell counts both runs: the right mechanism, of the divergences found."
    header = ["Mechanism", *(f"{judge}, {arm.value}" for judge, arm in columns)]
    return ["### By mechanism, of those found", "", note, "", *_table(header, rows), ""]


def _false_alarm_reasons(naming: Naming) -> list[str]:
    counts: Counter[tuple[str, str, JudgeArm]] = Counter()
    for reason in naming.false_alarm_reasons:
        counts[reason.reason, reason.judge, reason.arm] += reason.count
    if not counts:
        return []
    names = {mechanism.value: text.label for mechanism, text in MECHANISM_TEXT.items()}
    order = [*names, *GROUPS, "none", "unreadable"]
    columns = sorted({(judge, arm) for _, judge, arm in counts})
    rows = [
        [names.get(reason, reason.capitalize()), *(str(counts[(reason, *c)]) for c in columns)]
        for reason in order
        if any(key[0] == reason for key in counts)
    ]
    note = "Each cell counts both runs: the flags on answers the gold does not call divergent."
    header = ["Reason", *(f"{judge}, {arm.value}" for judge, arm in columns)]
    return ["### What was found wrong where nothing is", "", note, "", *_table(header, rows), ""]


def _naming(scores: ScoreSet) -> list[str]:
    naming = scores.naming
    if naming is None:
        return []
    labels = _judge_label(scores)
    overall = naming.agreement[0]
    intro = (
        f"`{naming.mapper}` read each of the {naming.descriptions:,} descriptions the open arm "
        "wrote, with the words the judge quoted and nothing else, and named the mechanism each "
        f"describes or said that none fits; {naming.unreadable} of its replies could not be "
        f"read. `{naming.checked_by}` mapped {overall.same.n} of them without seeing its "
        "choices. No prediction was made about any of these figures, so they are exploratory."
    )
    rows = [
        [
            "All" if a.judge is None else labels.get(a.judge, a.judge),
            *(format_cell(e) for e in (a.same, a.kappa_mechanism, a.kappa_tier)),
        ]
        for a in naming.agreement
    ]
    header = ["Descriptions by", "The same choice", "κ, mechanism", "κ, tier"]
    return [
        f"## {NAMING_HEADING}",
        "",
        intro,
        "",
        *_table(header, rows),
        "",
        LEVEL_NOTE[naming.level],
        "",
        *(_naming_by_group(naming, labels) if naming.figures else []),
        *_naming_by_mechanism(naming),
        *_false_alarm_reasons(naming),
    ]


def _where_described(scores: ScoreSet) -> str:
    """The pointer from the open arm's empty cells to what the report says of its descriptions."""
    if scores.naming is None:
        return ""
    subject = (
        "Why the descriptions are not used" if scores.naming.level == "none" else "What they say"
    )
    return f" {subject} is under *{NAMING_HEADING}*."


def render_report(scores: ScoreSet) -> str:
    lines = [*_preamble(scores), "", *_provenance(scores), *_raters(scores), ""]
    if any(figure.arm is JudgeArm.OPEN for figure in scores.figures):
        lines += [OPEN_ARM_NOTE + _where_described(scores), ""]
    lines += ["## Detection against the expert's labels", ""]
    lines += [*_run_rows(scores, "detection", DETECTION_COLUMNS), ""]
    registers = {f.source_register for f in scores.figures if f.section == "register"}
    if registers:
        lines += ["## By register", ""]
    for register in (r for r in Register if r in registers):
        lines += [f"### {REGISTER_HEADINGS[register]}", ""]
        lines += [*_run_rows(scores, "register", DETECTION_COLUMNS, register=register), ""]
    if any(figure.section == "tier" for figure in scores.figures):
        lines += ["## By tier", "", BELOW_FLOOR_NOTE, ""]
        for tier in Tier:
            lines += [f"### {tier.value.capitalize()}", ""]
            lines += [*_run_rows(scores, "tier", TIER_COLUMNS, tier=tier), ""]
    lines += ["## By mechanism", ""]
    for mechanism in Mechanism:
        lines += [f"### {MECHANISM_TEXT[mechanism].label}", ""]
        lines += [*_run_rows(scores, "mechanism", MECHANISM_COLUMNS, mechanism=mechanism), ""]
    lines += _naming(scores)
    lines += _agreement(
        scores,
        "self_agreement",
        "## Self-agreement: run 1 against run 2",
        ["κ, run 1 and run 2", "κ, run 1 and gold", "κ, run 2 and gold", "Difference"],
    )
    lines += [""]
    lines += _agreement(
        scores,
        "judge_agreement",
        "## Judge against judge",
        ["κ, the two judges", "κ, first judge and gold", "κ, second judge and gold", "Difference"],
    )
    lines += ["", *_disagreements(scores), "", *_adjudication(scores)]
    return "\n".join(lines) + "\n"
