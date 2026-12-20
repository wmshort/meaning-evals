"""Items a build replaces are kept, with what they were billed (ADR 0005)."""

from __future__ import annotations

from pathlib import Path

from meaning_evals.jsonl import read_records, write_records
from meaning_evals.replaced import saving_replaced
from meaning_evals.schema import Item, ItemKind

from .builders import make_item


def _paths(tmp_path: Path) -> tuple[Path, Path]:
    return tmp_path / "items.jsonl", tmp_path / "replaced.jsonl"


def _old() -> list[Item]:
    return [
        make_item("p01-first", ItemKind.FAITHFUL),
        make_item("p02-first", ItemKind.FAITHFUL, passage_id="p02"),
    ]


def _rebuilt(item: Item, suffix: str) -> Item:
    return item.model_copy(update={"answer": item.answer + suffix, "input_tokens": 7})


def test_a_save_that_drops_an_item_keeps_it_in_the_replaced_file(tmp_path: Path) -> None:
    items_path, replaced_path = _paths(tmp_path)
    old = _old()
    rebuilt = _rebuilt(old[0], " Apply early.")
    saving_replaced(items_path, replaced_path, old)([rebuilt, old[1]])
    assert read_records(items_path, Item) == [rebuilt, old[1]]
    assert read_records(replaced_path, Item) == [old[0]]


def test_a_save_that_drops_nothing_writes_no_replaced_file(tmp_path: Path) -> None:
    items_path, replaced_path = _paths(tmp_path)
    old = _old()
    added = make_item("p03-first", ItemKind.FAITHFUL, passage_id="p03")
    saving_replaced(items_path, replaced_path, old)([*old, added])
    assert read_records(items_path, Item) == [*old, added]
    assert not replaced_path.exists()


def test_each_save_keeps_only_what_it_drops_since_the_save_before(tmp_path: Path) -> None:
    items_path, replaced_path = _paths(tmp_path)
    old = _old()
    first, second = _rebuilt(old[0], " One."), _rebuilt(old[1], " Two.")
    save = saving_replaced(items_path, replaced_path, old)
    save([first, old[1]])
    save([first, second])
    assert read_records(replaced_path, Item) == old


def test_a_record_rewritten_with_the_same_answer_still_counts_as_replaced(tmp_path: Path) -> None:
    items_path, replaced_path = _paths(tmp_path)
    old = _old()
    same_text = old[0].model_copy(update={"input_tokens": 9, "output_tokens": 3})
    saving_replaced(items_path, replaced_path, old)([same_text, old[1]])
    assert same_text.id == old[0].id
    assert read_records(replaced_path, Item) == [old[0]]


def test_a_later_run_appends_to_what_earlier_runs_kept(tmp_path: Path) -> None:
    items_path, replaced_path = _paths(tmp_path)
    old = _old()
    earlier = make_item("p01-earlier", ItemKind.FAITHFUL)
    write_records(replaced_path, [earlier])
    saving_replaced(items_path, replaced_path, old)([_rebuilt(old[0], " Again."), old[1]])
    assert read_records(replaced_path, Item) == [earlier, old[0]]
