"""Reading William's faithful-answer review for the answers it sends back (ADR 0006).

What is tested: which entries become revisions, and each way an entry can fail to describe
an answer still in the items file. What is not tested: the page that writes the export,
which lives outside the repository. No mocking: the reader takes text and items.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from meaning_evals.errors import DataError
from meaning_evals.revision import read_revisions
from meaning_evals.schema import Item, ItemKind, PassageId

from .builders import make_item

NOTE = "The answer adds 'only'; the passage gives one way, not the only one."


def _entry(
    item: Item, verdict: str = "rebuild", note: str = NOTE, **changes: str
) -> dict[str, object]:
    entry: dict[str, object] = {
        "item_id": item.id,
        "passage_id": item.passage_id,
        "answer_sha256": hashlib.sha256(item.answer.encode()).hexdigest(),
        "verdict": verdict,
        "note": note,
        "checked_at": "2026-12-13T14:25:11.745Z",
    }
    return entry | changes


def _export(*entries: dict[str, object], **changes: object) -> str:
    export: dict[str, object] = {
        "format": "meaning-evals-faithful-review",
        "version": 1,
        "exported_at": "2026-12-13T14:30:00.000Z",
        "items": list(entries),
    }
    return json.dumps(export | changes)


SENT_BACK = make_item("p01-aaaa", ItemKind.FAITHFUL, passage_id="p01")
ACCEPTED = make_item("p02-bbbb", ItemKind.FAITHFUL, passage_id="p02")


def test_each_answer_sent_back_becomes_a_revision_with_its_note() -> None:
    text = _export(_entry(SENT_BACK), _entry(ACCEPTED, verdict="faithful", note=""))
    revisions = read_revisions(text, [SENT_BACK, ACCEPTED])
    assert list(revisions) == [PassageId("p01")]
    assert revisions[PassageId("p01")].earlier == SENT_BACK
    assert revisions[PassageId("p01")].note == NOTE


def test_an_answer_no_longer_in_the_items_file_is_refused() -> None:
    with pytest.raises(DataError, match="p01-aaaa, which is not in the items file"):
        read_revisions(_export(_entry(SENT_BACK)), [ACCEPTED])


def test_an_answer_changed_since_it_was_checked_is_refused() -> None:
    changed = SENT_BACK.model_copy(update={"answer": "You must register the boat."})
    with pytest.raises(DataError, match="p01-aaaa has changed since it was checked"):
        read_revisions(_export(_entry(SENT_BACK)), [changed])


def test_an_answer_sent_back_without_a_note_is_refused() -> None:
    with pytest.raises(DataError, match="p01-aaaa is sent back without a note"):
        read_revisions(_export(_entry(SENT_BACK, note="  ")), [SENT_BACK])


def test_an_entry_naming_an_item_that_is_not_a_faithful_answer_is_refused() -> None:
    twin = make_item("p01-cccc", ItemKind.NEAR_MISS, paired="p01-dddd")
    with pytest.raises(DataError, match="p01-cccc is a near_miss item, not a faithful answer"):
        read_revisions(_export(_entry(twin)), [twin])


def test_an_entry_whose_passage_disagrees_with_its_item_is_refused() -> None:
    with pytest.raises(DataError, match="p01-aaaa belongs to passage p01, not p02"):
        read_revisions(_export(_entry(SENT_BACK, passage_id="p02")), [SENT_BACK])


def test_a_review_that_sends_nothing_back_is_refused() -> None:
    text = _export(_entry(ACCEPTED, verdict="faithful", note=""))
    with pytest.raises(DataError, match="sends no answer back"):
        read_revisions(text, [ACCEPTED])


@pytest.mark.parametrize(
    "text",
    [
        _export(_entry(SENT_BACK), format="meaning-evals-passage-review"),
        _export(_entry(SENT_BACK), version=2),
        _export(_entry(SENT_BACK, verdict="unsure")),
        "not json",
    ],
    ids=["another-format", "another-version", "unknown-verdict", "not-json"],
)
def test_a_file_that_is_not_this_review_export_is_refused(text: str) -> None:
    with pytest.raises(DataError, match="is not a meaning-evals-faithful-review file"):
        read_revisions(text, [SENT_BACK])
