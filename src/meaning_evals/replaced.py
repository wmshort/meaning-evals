"""Items a build replaces, kept with what they were billed (ADR 0005).

A passage rebuilt with `build --passage` and a twin replaced with
`build --replace-duplicate-twins` drop records from the items file. Each dropped record was
a billed call, so `scripts/spend.py` must still count it. `saving_replaced` makes the `save`
that both builds call after each passage: it appends every record the new list no longer
holds to the replaced file, then writes the new list, as `build` always has.

Records are compared whole, not by id. An item's id hashes its answer, so a rebuild that
returned the same text would keep the id while the first call's tokens were lost; its
`generated_at` and tokens still differ, so the old record is kept. If a run stops between
the append and the write, the record is in both files; `scripts/spend.py` counts a replaced
record identical to a stored one once.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from meaning_evals.jsonl import append_record, write_records
from meaning_evals.schema import Item


def saving_replaced(
    items_path: Path, replaced_path: Path, existing: Sequence[Item]
) -> Callable[[list[Item]], None]:
    """A `save` that keeps in `replaced_path` each record dropped since the save before.

    The records last written are held for one build invocation, starting from `existing`,
    the items file as the build read it. Each save is linear in the number of items.
    """
    last_saved = {item.model_dump_json(): item for item in existing}

    def save(built: list[Item]) -> None:
        now_saved = {item.model_dump_json(): item for item in built}
        for record, item in last_saved.items():
            if record not in now_saved:
                append_record(replaced_path, item)
        write_records(items_path, built)
        last_saved.clear()
        last_saved.update(now_saved)

    return save
