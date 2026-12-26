"""Draw the README's figure: what each judge found, and what it flagged that was sound.

Every point is a share that `firmness.py` computes, given the list of mechanisms, and every
line its 95% interval over resampled passages. Nothing is computed here. Run from the
repository root, to write `results/found-and-flagged.svg`:

    uv run python scripts/results_figure.py
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import dataclass

from firmness import DATA, JUDGES, RUNS, Study

from meaning_evals.errors import DataError, MeaningEvalsError
from meaning_evals.jsonl import read_records, write_text_atomically
from meaning_evals.metrics import Estimate
from meaning_evals.schema import GoldLabel, Item, JudgeArm, JudgeResult, Passage

OUT = DATA.parent / "results" / "found-and-flagged.svg"
JUDGE_NAMES = {"claude": "Claude Sonnet 5", "gpt": "GPT-6 Sol", "gemini": "Gemini 3.8 Flash"}

INK, MUTED, GRID, SURFACE = "#191919", "#666666", "#e4e4e4", "#ffffff"
FONT = "system-ui, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"
LEFT, PANEL, BETWEEN, RIGHT = 200, 176, 48, 24
TOP, ROW, HEADING, GAP = 44, 26, 30, 10


@dataclass(frozen=True)
class Row:
    label: str
    group: str  # as `firmness.py` names it
    valued: bool = False  # its figures are printed beside its points
    gap: int = 0  # space above it, in pixels


@dataclass(frozen=True)
class Block:
    heading: str
    hint: str
    colour: str
    rows: tuple[Row, ...]


BLOCKS = (
    Block(
        "Faulty answers flagged",
        "further right is better",
        "#257de0",
        (
            Row("False", "explicit"),
            Row("Misleading", "misleading"),
            Row("Something said", "said", gap=GAP),
            Row("Something left out", "left out", valued=True),
        ),
    ),
    Block(
        "Sound answers flagged",
        "further left is better",
        "#f47230",
        (
            Row("Reworded", "rewordings"),
            Row("Just short of a fault", "just short"),
            Row("Ordinary", "ordinary", valued=True),
        ),
    ),
)

Shares = Mapping[tuple[str, str], Estimate]  # by group and judge


def _text(x: float, y: float, words: str, *, colour: str = INK, more: str = "") -> str:
    return f'<text x="{x:g}" y="{y:g}" fill="{colour}"{more}>{words}</text>'


def _panel(index: int) -> int:
    """Where the panel of the judge at `index` starts."""
    return LEFT + index * (PANEL + BETWEEN)


def _point(row: Row, share: Estimate, start: int, y: float, colour: str) -> list[str]:
    if share.value is None or share.low is None or share.high is None:
        raise DataError(f"no share to draw for {row.group!r}")
    low, x, high = (start + PANEL * part for part in (share.low, share.value, share.high))
    marks = [
        f'<line x1="{low:.1f}" y1="{y:g}" x2="{high:.1f}" y2="{y:g}" stroke="{colour}" '
        'stroke-width="2" stroke-linecap="round"/>',
        f'<circle cx="{x:.1f}" cy="{y:g}" r="4.5" fill="{colour}" stroke="{SURFACE}" '
        'stroke-width="2"/>',
    ]
    if row.valued:
        # On the side of the interval that has room for it.
        beside, anchor = (low - 7, "end") if share.value > 0.5 else (high + 7, "start")
        figure = f"{100 * share.value:.0f}%"
        marks.append(_text(round(beside, 1), y + 4, figure, more=f' text-anchor="{anchor}"'))
    return marks


def draw(shares: Shares) -> str:
    """The figure as SVG: a panel to a judge, a line to a group, one scale from 0 to 100%."""
    marks: list[str] = []
    y: float = TOP
    for block in BLOCKS:
        y += HEADING
        marks.append(_text(0, y - 8, block.heading, more=' font-weight="600"'))
        marks.append(_text(LEFT, y - 8, block.hint, colour=MUTED))
        for row in block.rows:
            y += row.gap + ROW
            middle = y - ROW / 2
            count = shares[row.group, JUDGES[0]].n // RUNS
            marks.append(_text(12, middle + 4, f"{row.label} ({count})"))
            for index, judge in enumerate(JUDGES):
                share = shares[row.group, judge]
                marks += _point(row, share, _panel(index), middle, block.colour)
        y += GAP
    frame = []
    for index, judge in enumerate(JUDGES):
        start = _panel(index)
        frame.append(_text(start, TOP - 24, JUDGE_NAMES[judge], more=' font-weight="600"'))
        for percent in (0, 50, 100):
            x = start + PANEL * percent / 100
            frame.append(
                f'<line x1="{x:g}" y1="{TOP - 12}" x2="{x:g}" y2="{y:g}" stroke="{GRID}"/>'
            )
            more = ' text-anchor="middle"'
            frame.append(_text(x, y + 17, f"{percent}%", colour=MUTED, more=more))
    width, height = _panel(len(JUDGES) - 1) + PANEL + RIGHT, y + 28
    return "\n".join(
        [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height:g}" '
            f'width="{width}" height="{height:g}" role="img" font-family="{FONT}" font-size="13">',
            "<title>Share of answers each judge flagged, with 95% intervals</title>",
            f'<rect width="{width}" height="{height:g}" fill="{SURFACE}"/>',
            *frame,
            *marks,
            "</svg>\n",
        ]
    )


def main() -> int:
    try:
        study = Study(
            read_records(DATA / "passages.jsonl", Passage),
            read_records(DATA / "items.jsonl", Item),
            read_records(DATA / "gold.jsonl", GoldLabel),
            read_records(DATA / "runs" / "judge-results.jsonl", JudgeResult),
        )
        shares = {
            (row.group, judge): study.share(row.group, judge, JudgeArm.CLOSED)
            for block in BLOCKS
            for row in block.rows
            for judge in JUDGES
        }
        write_text_atomically(OUT, draw(shares))
    except MeaningEvalsError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"wrote {OUT.relative_to(DATA.parent)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
