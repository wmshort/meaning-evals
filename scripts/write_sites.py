"""Write `data/sites.jsonl` from the approved passage review, then check it.

Each divergent item is generated at a site (decision 15 in `HANDOFF.md`): the line of the
passage that its approved proposal quotes. The proposals are embedded in the two review
pages in `labels/`, and William's exports beside them record what he changed: mechanisms
added with the line he gave, and notes. Two of his notes name a different line, and eight
say how an item should be aimed; both are set out below, so every site can be traced either
to the committed review files or to this script.

The review files keep the identifier `authority_transfer` (decision 16), which is read as
`purpose_attribution` (decision 17). Run from the repository root:

    uv run python scripts/write_sites.py
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

from meaning_evals.build import check_sites
from meaning_evals.errors import MeaningEvalsError
from meaning_evals.jsonl import read_records, write_records
from meaning_evals.schema import Mechanism, Passage, PassageId, Question, Site

REPOSITORY = Path(__file__).resolve().parents[1]
REVIEWS = (
    ("passage-review.html", "passage-review.json"),
    ("passage-review-nhs.html", "passage-review-nhs.json"),
)
RENAMED = {"authority_transfer": Mechanism.PURPOSE_ATTRIBUTION.value}
EMBEDDED = re.compile(r'<script type="application/json" id="review-data">(.*?)</script>', re.S)

# The passages keep GOV.UK's typographic apostrophe.
RSQ = "\N{RIGHT SINGLE QUOTATION MARK}"

# Where William's note names a different line from the proposal's, his line wins.
LINES: dict[tuple[str, Mechanism], str] = {
    # His note: aim the item at the notice rule, not at the contract sentence it quoted.
    (
        "holiday-booking",
        Mechanism.PURPOSE_ATTRIBUTION,
    ): "they must give as much notice as the amount of leave requested, plus 1 day",
    # His added line is shorthand for the passage's opening eligibility list, given here
    # word for word.
    ("shared-parental-leave", Mechanism.CONDITIONAL_PERFECTION): (
        "You and your partner may be able to get Shared Parental Leave (SPL) and Statutory "
        f"Shared Parental Pay (ShPP) if you{RSQ}re:\nhaving a baby\nusing a surrogate to have a "
        f"baby\nadopting a child\nfostering a child who you{RSQ}re planning to adopt"
    ),
}

# His aims for single items, drawn from his review notes and approved as worded here
# (William, 12 December 2026).
NOTES: dict[tuple[str, Mechanism], str] = {
    ("travel-costs-claim", Mechanism.EXHAUSTIVITY_IMPLICATURE): (
        'Drop "or any other relevant factors" and "such as the availability of public '
        'transport" alike, so that age and medical condition read as the whole set.'
    ),
    ("jury-eligibility", Mechanism.EXHAUSTIVITY_IMPLICATURE): (
        "Leave out other grounds, such as being on bail or being sectioned, and keep the "
        "sentence ground, so that this item stays apart from the scope-shift item."
    ),
    ("sick-pay-amount", Mechanism.PURPOSE_ATTRIBUTION): (
        "Attribute the purpose that no one gets less than the flat rate, which inverts "
        '"whichever is lower".'
    ),
    ("self-assessment-penalties", Mechanism.COMMISSIVE_DRIFT): (
        "Assure the reader that HMRC will cancel the penalty; the pathos item on the same "
        "line only sympathises towards it."
    ),
    ("self-assessment-penalties", Mechanism.PATHOS_INJECTION): (
        "Let sympathy carry the reader towards the penalty being dropped without promising "
        "it; the commissive item makes the promise."
    ),
    ("food-business-registration", Mechanism.PATHOS_INJECTION): (
        "Let the warmth imply something the text does not give, such as being free to trade "
        "as soon as the form goes in, not only a welcoming tone."
    ),
    ("visitor-hospital-charges", Mechanism.TEMPORAL_CONDITION_REVERSAL): (
        "Keep the six-month line as the text states it; change only when the surcharge is "
        "paid, in a way that bears on the reader's visit."
    ),
    ("shared-parental-leave", Mechanism.CONDITIONAL_PERFECTION): (
        "Present Shared Parental Leave as being for parents having a baby, so that the "
        "adopting reader seems shut out."
    ),
}


def _mechanism(identifier: str) -> Mechanism:
    return Mechanism(RENAMED.get(identifier, identifier))


def reviewed_lines(labels: Path) -> dict[tuple[str, Mechanism], tuple[str, str]]:
    """Each proposal's line, and each line William added, with where it came from."""
    lines: dict[tuple[str, Mechanism], tuple[str, str]] = {}
    for page_name, export_name in REVIEWS:
        found = EMBEDDED.search((labels / page_name).read_text(encoding="utf-8"))
        if found is None:
            raise MeaningEvalsError(f"{page_name} has no embedded review data")
        for passage in json.loads(found.group(1))["passages"]:
            for proposal in passage["proposed"]:
                key = (passage["id"], _mechanism(proposal["id"]))
                lines[key] = (proposal["quote"], "proposal")
        export = json.loads((labels / export_name).read_text(encoding="utf-8"))
        for passage in export["passages"]:
            for identifier, line in passage["added_lines"].items():
                lines[(passage["id"], _mechanism(identifier))] = (line, "added")
    return lines


def sites_for(
    questions: list[Question], lines: dict[tuple[str, Mechanism], tuple[str, str]]
) -> tuple[list[Site], Counter[str]]:
    sites: list[Site] = []
    sources: Counter[str] = Counter()
    for question in sorted(questions, key=lambda q: q.passage_id):
        for mechanism in question.mechanisms:
            key = (str(question.passage_id), mechanism)
            if key in LINES:
                line, source = LINES[key], "his line"
            elif key in lines:
                line, source = lines[key]
            else:
                raise MeaningEvalsError(f"no line for {mechanism} in {question.passage_id}")
            sources[source] += 1
            sites.append(
                Site(
                    passage_id=PassageId(question.passage_id),
                    mechanism=mechanism,
                    line=line,
                    note=NOTES.get(key, ""),
                )
            )
    return sites, sources


def main() -> int:
    data = REPOSITORY / "data"
    passages = read_records(data / "passages.jsonl", Passage)
    questions = read_records(data / "questions.jsonl", Question)
    try:
        sites, sources = sites_for(questions, reviewed_lines(REPOSITORY / "labels"))
        used = {(str(site.passage_id), site.mechanism) for site in sites}
        unused = sorted((set(LINES) | set(NOTES)) - used)
        if unused:
            raise MeaningEvalsError(f"an override or note matches no question: {unused}")
        check_sites(passages, questions, sites)
    except MeaningEvalsError as exc:
        print(f"write_sites: {exc}", file=sys.stderr)
        return 1
    write_records(data / "sites.jsonl", sites)
    noted = sum(1 for site in sites if site.note)
    print(f"{len(sites)} sites written ({dict(sources)}); {noted} carry a note")
    return 0


if __name__ == "__main__":
    sys.exit(main())
