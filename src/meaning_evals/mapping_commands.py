"""The commands that map the open arm's descriptions: mapping-sheet, map, import-mapping.

Nothing they log says what a model chose, because the expert maps a sample of the same
descriptions without knowing (ADR 0011). What was chosen is in `data/mappings.jsonl`.
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from meaning_evals.config import MappingSettings, load_mapping_settings
from meaning_evals.context import Context
from meaning_evals.errors import DataError
from meaning_evals.jsonl import (
    append_record,
    read_records,
    read_records_if_present,
    write_records,
)
from meaning_evals.mapping import Description, Mapper, descriptions, draw_sample, run_mapping
from meaning_evals.mapping_sheet import import_mappings, write_mapping_sheet
from meaning_evals.prompts import load_prompts
from meaning_evals.schema import DescriptionMapping, JudgeResult

if TYPE_CHECKING:
    Commands = argparse._SubParsersAction[argparse.ArgumentParser]

log = logging.getLogger("meaning_evals")


def _settings(ctx: Context) -> MappingSettings:
    return load_mapping_settings(ctx.layout.mapping_settings, ctx.settings)


def _described(ctx: Context) -> list[Description]:
    return descriptions(read_records(ctx.layout.judge_results, JudgeResult))


def _sample(ctx: Context) -> tuple[list[Description], int]:
    """The expert's sample and the worksheet seed it is drawn with."""
    seed = ctx.settings.worksheet.seed
    return draw_sample(_described(ctx), _settings(ctx).sample_per_judge, seed), seed


def _map(ctx: Context, args: argparse.Namespace) -> int:
    settings = _settings(ctx)
    chosen = settings.chosen()
    provider = ctx.providers({chosen.provider})[chosen.provider]
    path = ctx.layout.mappings
    calls = run_mapping(
        _described(ctx),
        Mapper(chosen, provider),
        read_records_if_present(path, DescriptionMapping),
        load_prompts(ctx.layout.prompts_dir),
        ctx.now,
        lambda mapping: append_record(path, mapping),
        settings.workers,
    )
    log.info("event=mapped mapper=%s new_calls=%d path=%s", chosen.model, calls, path)
    return 0


def _mapping_sheet(ctx: Context, args: argparse.Namespace) -> int:
    sample, seed = _sample(ctx)
    path = args.out or ctx.layout.mapping_sheet
    write_mapping_sheet(path, sample, seed, args.annotator)
    log.info(
        "event=mapping_sheet_written annotator=%s descriptions=%d path=%s",
        args.annotator,
        len(sample),
        path,
    )
    return 0


def _import_mapping(ctx: Context, args: argparse.Namespace) -> int:
    """File the expert's mappings beside the model's, in place of any earlier import of his."""
    try:
        text = args.export.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise DataError(f"cannot read the export {args.export}: {exc}") from exc
    annotator = args.annotator.strip()
    if annotator in {candidate.model for candidate in _settings(ctx).candidates}:
        raise DataError(f"{annotator} is a candidate mapper, not a person's name")
    sample, seed = _sample(ctx)
    imported = import_mappings(text, sample, seed, annotator)
    path = ctx.layout.mappings
    others = [
        mapping
        for mapping in read_records_if_present(path, DescriptionMapping)
        if mapping.rater != annotator
    ]
    write_records(path, [*others, *imported])
    log.info("event=mappings_imported annotator=%s mappings=%d", annotator, len(imported))
    return 0


def add_mapping_commands(commands: Commands) -> None:
    sheet = commands.add_parser(
        "mapping-sheet", help="write the sheet on which the expert maps a sample blind"
    )
    sheet.add_argument("--annotator", required=True, help="whose sheet this is")
    sheet.add_argument("--out", type=Path, help="where to write the HTML file")
    sheet.set_defaults(handler=_mapping_sheet)
    mapping = commands.add_parser(
        "map", help="have the chosen model map every open-arm description onto a mechanism"
    )
    mapping.set_defaults(handler=_map)
    importing = commands.add_parser("import-mapping", help="import the mapping sheet's export")
    importing.add_argument("export", type=Path, help="the JSON file the sheet exported")
    importing.add_argument("--annotator", required=True, help="who produced the export")
    importing.set_defaults(handler=_import_mapping)
