from __future__ import annotations

import re
from typing import Any

from meaning_evals.report import NAMING_HEADING, format_cell, render_report
from meaning_evals.schema import Mechanism
from meaning_evals.scoring import Figure, ScoreSet

from .builders import make_gold
from .test_naming import MAPPED, _naming
from .test_scoring import FIRST_PASS, GOLD, PAIRED, POLARITY, SCOPE, SPAN, _score
from .test_scoring_v2 import _closed, _open
from .test_scoring_v2 import _score as _score_v2

SCOPE_SHIFT = Mechanism.SCOPE_SHIFT


def _cells(markdown: str) -> list[str]:
    return [cell.strip() for line in markdown.splitlines() for cell in line.split("|")[1:-1]]


def test_every_figure_cell_carries_its_n() -> None:
    markdown = render_report(_score())
    figure_cells = [c for c in _cells(markdown) if re.match(r"^(-?\d\.\d\d \[|n/a)", c)]
    assert figure_cells
    assert all(re.search(r"n=\d+$", cell) for cell in figure_cells)


def test_results_are_reported_under_the_model_the_responses_reported() -> None:
    markdown = render_report(_score())
    assert "a (a-model-2026)" in markdown
    assert "| a | a-model | a-model-2026 | 0.0 | not set | closed | 1 | 6 | 0 |" in markdown


def test_false_alarms_on_recently_changed_guidance_have_their_own_column() -> None:
    markdown = render_report(_score())
    assert "False alarms: recently changed guidance" in markdown
    assert "False alarms: other guidance" in markdown


def test_a_known_figure_appears_with_its_interval() -> None:
    scores = _score()
    kappa = next(
        f
        for f in scores.figures
        if f.section == "detection" and f.judge == "a" and f.run == 1 and f.metric == "kappa_binary"
    )
    assert format_cell(kappa).startswith("0.67 [")
    assert format_cell(kappa) in render_report(scores)


def test_undefined_figures_read_as_not_available() -> None:
    undefined = Figure(
        section="detection",
        judge="a",
        metric="precision",
        value=None,
        low=None,
        high=None,
        n=0,
        interval="exact",
    )
    assert format_cell(undefined) == "n/a n=0"
    no_interval = undefined.model_copy(update={"value": 0.5, "n": 2})
    assert format_cell(no_interval) == "0.50 [no interval] n=2"


def test_disagreements_between_intent_and_gold_are_listed() -> None:
    markdown = render_report(_score())
    assert "| d3 | divergent | scope_shift | no | none |" in markdown


def test_report_names_every_section() -> None:
    markdown = render_report(_score())
    for heading in (
        "## Judges and the models their responses reported",
        "## Detection against the expert's labels",
        "## By register",
        "### GOV.UK",
        "## By tier",
        "### Stance",
        "## By mechanism",
        "### Scope shift",
        "## Self-agreement: run 1 against run 2",
        "## Judge against judge",
        "## Where the expert and the generation intent disagree",
        "## Labels sent to adjudication",
    ):
        assert heading in markdown


def test_labels_sent_to_adjudication_are_tabled_by_pair_and_by_extension() -> None:
    gold = [
        make_gold("d1", True, SCOPE, SPAN, extension=True) if g.item_id == "d1" else g
        for g in PAIRED
    ]
    markdown = render_report(_score(gold=gold))
    section = markdown.split("## Labels sent to adjudication", 1)[1]
    assert "| Scope shift | Polarity reversal | 1 |" in section
    assert "| Scope shift | 1 | 1 |" in section
    assert "| Polarity reversal | 1 | 0 |" in section
    assert "| Hedge deletion |" not in section


def test_without_labels_sent_to_adjudication_the_section_says_so() -> None:
    section = render_report(_score()).split("## Labels sent to adjudication", 1)[1]
    assert "No label records two mechanisms." in section
    assert "No label is an extension." in section


def test_a_disagreement_shows_both_recorded_mechanisms() -> None:
    relevance = Mechanism.RELEVANCE_SHIFT
    gold = [
        make_gold("d1", True, POLARITY, SPAN, second=relevance) if g.item_id == "d1" else g
        for g in GOLD
    ]
    markdown = render_report(_score(gold=gold))
    row = "| d1 | divergent | scope_shift | yes | polarity_reversal or relevance_shift |"
    assert row in markdown


def test_the_report_names_the_gold_file_it_was_scored_against() -> None:
    assert "against the gold labels in `data/gold.jsonl`" in render_report(_score())


def test_raters_are_listed_with_the_file_their_labels_came_from() -> None:
    markdown = render_report(_score(raters=(FIRST_PASS,)))
    assert "## Other raters" in markdown
    assert "| first-pass | data/first-pass.jsonl | 4 | 1 |" in markdown
    assert "first-pass (labels from data/first-pass.jsonl)" in markdown


def test_without_raters_there_is_no_raters_section() -> None:
    assert "## Other raters" not in render_report(_score())


def test_the_report_says_which_figures_carry_which_interval() -> None:
    markdown = render_report(_score())
    assert "exact Clopper-Pearson interval" in markdown
    assert "percentile bootstrap interval" in markdown


def test_the_mechanism_view_counts_every_mechanism_and_none() -> None:
    """Every mechanism in the inventory, and "none" for an answer that does not diverge."""
    markdown = render_report(_score())
    assert f"mechanism ({len(Mechanism) + 1} labels)" in markdown
    assert "seven labels" not in markdown


def _section(markdown: str, heading: str) -> list[list[str]]:
    """The rows of the first table under `heading`, its header first."""
    body = markdown.split(f"{heading}\n", 1)[1].split("\n#", 1)[0]
    rows = [line.split("|")[1:-1] for line in body.splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in row] for row in rows if "---" not in row[0]]


def test_each_arm_has_its_own_row_and_the_open_arm_only_the_figures_its_verdicts_give() -> None:
    header, *rows = _section(render_report(_score_v2()), "## Detection against the expert's labels")
    assert [row[:3] for row in rows] == [
        ["a (a-model-2026)", "closed", "1"],
        ["a (a-model-2026)", "open", "1"],
    ]
    by_arm = {row[1]: dict(zip(header, row, strict=True)) for row in rows}
    assert by_arm["closed"]["Precision"].startswith("0.80 [")
    assert by_arm["open"]["Precision"].startswith("0.75 [")
    assert by_arm["closed"]["κ, mechanism"].endswith("n=10")
    assert by_arm["open"]["κ, mechanism"] == ""
    assert by_arm["closed"]["False alarms: just below a floor"].startswith("0.50 [")
    assert by_arm["closed"]["False alarms: unprompted answers"].startswith("0.00 [")


def test_the_report_says_why_the_open_arms_cells_are_empty() -> None:
    note = "its other cells are empty"
    assert note in render_report(_score_v2())
    assert note not in render_report(_score_v2(_closed()))


def test_registers_and_tiers_are_tabled_under_their_own_headings() -> None:
    markdown = render_report(_score_v2())
    header, closed, _ = _section(markdown, "### NHS website")
    assert dict(zip(header, closed, strict=True))["Recall"] == "1.00 [0.16, 1.00] n=2"
    header, closed, opened = _section(markdown, "### Stance")
    stance = dict(zip(header, closed, strict=True))
    assert stance["Named the tier"] == "1.00 [0.16, 1.00] n=2"
    assert stance["Named the mechanism"].startswith("0.50 [")
    assert stance["False alarms: just below its floors"].startswith("1.00 [")
    assert dict(zip(header, opened, strict=True))["Named the tier"] == ""
    assert dict(zip(header, opened, strict=True))["Detected, any mechanism"].startswith("0.00 [")


def test_agreement_tables_name_the_arm() -> None:
    results = [*_closed(), *_closed(run=2), *_open(), *_open(run=2)]
    markdown = render_report(_score_v2(results))
    header, *rows = _section(markdown, "## Self-agreement: run 1 against run 2")
    assert header[1] == "Arm"
    assert {row[1] for row in rows} == {"closed", "open"}


def test_the_report_says_whose_labels_the_gold_is() -> None:
    sentence = "its ruling where there is one (1 of 10 items) and `a1`'s label elsewhere"
    assert sentence in render_report(_score_v2())
    assert "There are no rulings: the gold is `wms`'s labels." in render_report(_score())


def _scores_with_naming(his: dict[str, Any]) -> ScoreSet:
    return _score_v2([*_closed(), *_open()]).model_copy(update={"naming": _naming(his)})


WITHIN_A_TIER = {**MAPPED, "e1": SCOPE_SHIFT, "e2": SCOPE_SHIFT, "n1": Mechanism.DEONTIC_REVERSAL}
ALL_DIFFERENT = {
    "e1": Mechanism.PATHOS_INJECTION,
    "e2": Mechanism.SCALAR_STRENGTHENING,
    "m1": SCOPE_SHIFT,
    "m2": Mechanism.DEONTIC_REVERSAL,
    "n1": Mechanism.HEDGE_DELETION,
}


def test_without_a_checked_mapping_the_report_has_no_section_for_it() -> None:
    markdown = render_report(_score_v2())
    assert NAMING_HEADING not in markdown


def test_the_descriptions_are_reported_after_how_far_the_expert_agrees() -> None:
    markdown = render_report(_scores_with_naming(MAPPED))
    assert "its other cells are empty" in markdown
    assert f"What they say is under *{NAMING_HEADING}*." in markdown
    assert "`m` read each of the 5 descriptions" in markdown
    assert "`a1` mapped 5 of them without seeing its choices" in markdown
    assert "they are exploratory" in markdown
    header, overall, judge = _section(markdown, f"## {NAMING_HEADING}")
    assert header == ["Descriptions by", "The same choice", "κ, mechanism", "κ, tier"]
    assert overall[:2] == ["All", "1.00 [0.48, 1.00] n=5"]
    assert judge[0] == "a (a-model-2026)"


def test_each_group_sets_the_open_arm_beside_the_closed() -> None:
    markdown = render_report(_scores_with_naming(MAPPED))
    header, closed, _, opened = _section(markdown, "### Misleading divergences found")
    closed_row, open_row = (dict(zip(header, row, strict=True)) for row in (closed, opened))
    assert (closed_row["Arm"], open_row["Arm"]) == ("closed", "open")
    assert closed_row["The right mechanism"].startswith("0.50 [")
    assert closed_row["No mechanism fits"] == ""
    assert open_row["No mechanism fits"].endswith("n=2")


def test_mechanisms_and_false_alarms_are_counted_for_each_judge_and_arm() -> None:
    markdown = render_report(_scores_with_naming(MAPPED))
    header, *rows = _section(markdown, "### By mechanism, of those found")
    assert header == ["Mechanism", "a, closed", "a, open"]
    # The closed arm found one in each run, and named it rightly in the first.
    assert ["Pathos injection", "1 of 2", "1 of 1"] in rows
    assert ["Scope shift", "0 of 0", "0 of 1"] in rows
    assert len(rows) == len(Mechanism)
    _, *reasons = _section(markdown, "### What was found wrong where nothing is")
    assert reasons == [["Scope shift", "0", "1"], ["Hedge deletion", "1", "0"]]


def test_with_agreement_on_the_tiers_alone_no_mechanism_is_reported() -> None:
    markdown = render_report(_scores_with_naming(WITHIN_A_TIER))
    assert "κ over the mechanisms falls short of 0.80" in markdown
    assert "### By mechanism, of those found" not in markdown
    header, *_ = _section(markdown, "### Explicit divergences found")
    assert header[3:] == ["The right group", "No mechanism fits"]
    _, *reasons = _section(markdown, "### What was found wrong where nothing is")
    assert [row[0] for row in reasons] == ["Explicit", "Misleading"]


def test_with_too_little_agreement_the_report_gives_the_agreement_and_stops() -> None:
    markdown = render_report(_scores_with_naming(ALL_DIFFERENT))
    assert "Over all the descriptions, neither κ reaches 0.80" in markdown
    assert "0.00 [0.00, 0.52] n=5" in markdown
    assert "What they say is under" not in markdown
    assert f"Why the descriptions are not used is under *{NAMING_HEADING}*." in markdown
    assert "divergences found" not in markdown.split(f"## {NAMING_HEADING}")[1]
    assert "### What was found wrong where nothing is" not in markdown
