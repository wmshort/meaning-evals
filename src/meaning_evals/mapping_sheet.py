"""The expert's blind check of the mapper: one page of descriptions, and its import.

The page shows a drawn sample of the descriptions the judges wrote in the open arm, each
with the words the judge quoted, and asks of each the question the mapper is asked
(`prompts/map_description.txt`). It shows what the mapper sees and nothing else: no
passage, question or answer, and no sign of which judge wrote a description or of which
answer it is about. Each card goes by an opaque name made from its source and the seed, so
the page's own data gives none of that away, and the import matches the names back.

The sample is drawn again at import from the same results and seed. The export must map
every description in it once and nothing else, and every problem is reported together.
"""

from __future__ import annotations

import hashlib
import random
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from meaning_evals.errors import DataError
from meaning_evals.jsonl import write_text_atomically
from meaning_evals.mapping import Description
from meaning_evals.schema import DescriptionMapping, Mechanism
from meaning_evals.worksheet import (
    ShownMechanism,
    ShownTier,
    render_page,
    shown_mechanisms,
    shown_tiers,
)

EXPORT_FORMAT: Literal["meaning-evals-mapping"] = "meaning-evals-mapping"
EXPORT_VERSION: Literal[1] = 1
TEMPLATE = "mapping.html"
CARD_NAME_LENGTH = 12


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ShownDescription(_Strict):
    id: str
    description: str
    quoted: str


class MappingPayload(_Strict):
    format: Literal["meaning-evals-mapping"]
    version: Literal[1]
    seed: int
    annotator: str
    storage_key: str
    tiers: tuple[ShownTier, ...]
    mechanisms: tuple[ShownMechanism, ...]
    cards: tuple[ShownDescription, ...]


class ExportedMapping(_Strict):
    id: str
    choice: Mechanism | Literal["none"]
    mapped_at: AwareDatetime


class MappingExport(_Strict):
    format: Literal["meaning-evals-mapping"]
    version: Literal[1]
    seed: int
    annotator: str
    mappings: tuple[ExportedMapping, ...]


def card_name(description: Description, seed: int) -> str:
    """The name a description goes by on the page, which says nothing about its source."""
    source = "\x1f".join(str(part) for part in (seed, "card", *description.source))
    return hashlib.sha256(source.encode()).hexdigest()[:CARD_NAME_LENGTH]


def _named(sample: Sequence[Description], seed: int) -> dict[str, Description]:
    named = {card_name(description, seed): description for description in sample}
    if len(named) != len(sample):
        raise DataError("two descriptions in the sample would share a card name")
    return named


def mapping_payload(sample: Sequence[Description], seed: int, annotator: str) -> MappingPayload:
    """The data for one annotator's sheet, the cards in an order drawn for that annotator."""
    if not annotator.strip():
        raise DataError("a mapping sheet needs an annotator name")
    if not sample:
        raise DataError("there are no descriptions to map; run the judges' open arm first")
    named = _named(sample, seed)
    names = sorted(named)
    digest = hashlib.sha256(("\n".join(names) + f"\x1f{annotator}").encode()).hexdigest()
    random.Random(f"{seed}\x1f{annotator}").shuffle(names)  # noqa: S311 - not a secret
    return MappingPayload(
        format=EXPORT_FORMAT,
        version=EXPORT_VERSION,
        seed=seed,
        annotator=annotator,
        storage_key=f"{EXPORT_FORMAT}:{digest[:16]}",
        tiers=shown_tiers(),
        mechanisms=shown_mechanisms(),
        cards=tuple(
            ShownDescription(id=name, description=named[name].text, quoted=named[name].quoted)
            for name in names
        ),
    )


def write_mapping_sheet(
    path: Path, sample: Sequence[Description], seed: int, annotator: str
) -> None:
    write_text_atomically(path, render_page(TEMPLATE, mapping_payload(sample, seed, annotator)))


def _parse(text: str) -> MappingExport:
    try:
        return MappingExport.model_validate_json(text)
    except ValidationError as exc:
        first = exc.errors(include_url=False)[0]
        where = ".".join(str(part) for part in first["loc"]) or "document"
        raise DataError(
            f"the file is not a mapping sheet's export ({where}: {first['msg']})"
        ) from exc


def import_mappings(
    text: str, sample: Sequence[Description], seed: int, annotator: str
) -> list[DescriptionMapping]:
    """One mapping by `annotator` for every description in `sample`, or every problem found."""
    export = _parse(text)
    if export.annotator.strip() != annotator.strip():
        raise DataError(
            f"the export was produced by {export.annotator!r}, but is being imported as "
            f"{annotator!r}; import it under its own annotator"
        )
    if export.seed != seed:
        raise DataError(f"the sheet was drawn with seed {export.seed}, not {seed}")
    named = _named(sample, seed)
    chosen: dict[str, ExportedMapping] = {}
    problems = []
    for mapping in export.mappings:
        if mapping.id in chosen:
            problems.append(f"{mapping.id}: mapped twice")
        elif mapping.id not in named:
            problems.append(f"{mapping.id}: not in the sample")
        chosen[mapping.id] = mapping
    if absent := sorted(named.keys() - chosen.keys()):
        problems.append(f"{len(absent)} of {len(named)} not mapped, the first {absent[0]}")
    if problems:
        listed = "\n".join(f"- {problem}" for problem in problems)
        raise DataError(f"the export has {len(problems)} problem(s):\n{listed}")
    return [
        DescriptionMapping(
            rater=annotator.strip(),
            item_id=description.item_id,
            judge=description.judge,
            run=description.run,
            choice=chosen[name].choice,
            mapped_at=chosen[name].mapped_at,
        )
        for name, description in sorted(named.items(), key=lambda pair: pair[1].order())
    ]
