"""Consistent chart styling and the save-to-reports convention (PLAN.md §4.1).

Charts are PNGs written into ``analysis/reports/`` by this layer; markdown
reports reference them by relative path. Experiments never call matplotlib
directly for saving — they build a figure and hand it to :func:`save_figure`.
"""

from __future__ import annotations

import matplotlib
matplotlib.use("Agg")  # headless: scripts, not notebooks

import matplotlib.pyplot as plt
from pathlib import Path

from .paths import REPORTS_DIR

#: Shared style so every report's charts look like one family.
STYLE = {
    "figure.dpi": 110,
    "savefig.dpi": 150,
    "axes.grid": True,
    "grid.alpha": 0.3,
    "font.size": 10,
}

#: One color per provider, used consistently across all reports.
PROVIDER_COLORS = {
    "local": "#4c72b0",
    "gemini": "#dd8452",
    "openai": "#55a868",
    "claude": "#c44e52",
}


def apply_style() -> None:
    plt.rcParams.update(STYLE)


def save_figure(fig, name: str, reports_dir: Path | None = None) -> Path:
    """Save ``fig`` as ``reports/<name>.png`` (creating the dir) and close it.

    ``name`` may include a subdirectory (e.g. ``"leaderboard/bias"``).
    Returns the absolute path written.
    """
    out_dir = Path(reports_dir) if reports_dir else REPORTS_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{name}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path


def provider_color(provider: str) -> str:
    return PROVIDER_COLORS.get(provider, "#7f7f7f")
