"""The README's figure, drawn from shares set by hand.

What is tested: where a share and its interval are drawn, which shares have their figure
printed, and that a share nobody could compute stops the drawing. What is not: the shares
themselves (`test_firmness.py`), and how the figure looks.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

from meaning_evals.errors import DataError
from meaning_evals.metrics import Estimate

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_script("check_predictions")  # each script imports the one before it by name
_script("firmness")
figure = _script("results_figure")

GROUPS = [row.group for block in figure.BLOCKS for row in block.rows]
HALF = Estimate(value=0.5, low=0.25, high=0.75, n=20, interval="bootstrap")


def _shares(**changed: Estimate) -> dict[tuple[str, str], Estimate]:
    """Every share a half, but for the first judge's share of each group in `changed`."""
    shares = {(group, judge): HALF for group in GROUPS for judge in figure.JUDGES}
    first = figure.JUDGES[0]
    return shares | {(name.replace("_", " "), first): share for name, share in changed.items()}


def test_a_share_is_drawn_at_its_place_on_its_judges_scale() -> None:
    drawn = figure.draw(_shares())
    for index in range(len(figure.JUDGES)):
        start = figure.LEFT + index * (figure.PANEL + figure.BETWEEN)
        assert drawn.count(f'<circle cx="{start + figure.PANEL / 2:.1f}"') == len(GROUPS)
        low, high = start + figure.PANEL / 4, start + 3 * figure.PANEL / 4
        assert len(re.findall(f'x1="{low:.1f}" y1="[^"]+" x2="{high:.1f}"', drawn)) == len(GROUPS)


def test_a_group_is_counted_in_answers_and_not_in_replies() -> None:
    assert "Something left out (10)" in figure.draw(_shares())


def test_only_the_rows_chosen_for_it_have_their_figures_printed() -> None:
    share = Estimate(value=0.91, low=0.9, high=0.92, n=20, interval="bootstrap")
    assert ">91%<" in figure.draw(_shares(left_out=share))
    assert ">91%<" not in figure.draw(_shares(explicit=share))


def test_a_share_that_could_not_be_computed_stops_the_drawing() -> None:
    nothing = Estimate(value=None, low=None, high=None, n=0, interval="bootstrap")
    with pytest.raises(DataError, match="ordinary"):
        figure.draw(_shares(ordinary=nothing))
