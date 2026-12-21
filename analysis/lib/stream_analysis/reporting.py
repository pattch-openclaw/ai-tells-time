"""Markdown report generation for analysis experiments.

Experiments accumulate *statistics* (counts, tables, verdicts) — not log
lines — and hand them to a per-experiment report builder. This module
provides the pieces every builder needs:

* :class:`Report` — accumulates well-formed markdown blocks (headings,
  prose, bullet lists, statistics tables, chart images) and renders them
  through ``mdformat`` with GitHub-Flavored Markdown, so output is
  canonically formatted and byte-stable across runs (reports regenerate
  identically, per the project's idempotence rule).
* :meth:`Report.stats` — two-column label/value table for key statistics.
* :meth:`Report.table` — a full DataFrame as a markdown table.
* :meth:`Report.figure` — embeds a chart PNG by path relative to the
  report file.

Typical use, in an experiment's ``run.py``::

    from stream_analysis import db, reporting

    def build_report(stats: MyStats) -> reporting.Report:
        report = reporting.Report("Data quality report")
        report.heading("Coverage")
        report.stats({"rows": stats.total, "providers": stats.n_providers})
        report.figure("data_quality/rows_per_day.png", "Rows captured per day")
        return report

    report = build_report(stats)
    report.write(paths.REPORTS_DIR / "data_quality.md")

Values passed to :meth:`Report.stats` are formatted deterministically:
``int`` gets thousands separators, ``None`` renders as an em dash, and
anything else is used as-is (pre-format floats/strings at the call site
when precision matters).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Iterable, Mapping

import mdformat

__all__ = ["Report"]

#: GFM enables pipe tables, strikethrough, and task lists — the extensions
#: our reports actually use. mdformat's output is canonical, so re-rendering
#: an already-formatted report is a no-op (idempotence).
_MD_EXTENSIONS = ("gfm",)


def _esc(text: str) -> str:
    """Escape pipe characters so free text cannot break a pipe table."""
    return text.replace("|", "\\|")


def _fmt_stat(value: Any) -> str:
    """Deterministic string form for a statistics-table value."""
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return f"{value:,}"
    return _esc(str(value))


class Report:
    """A markdown report assembled from blocks and rendered canonically.

    Blocks are accumulated in order and joined with blank lines at render
    time; ``mdformat`` then normalizes the whole document (table alignment,
    list markers, spacing). Rendering is deterministic: the same block
    sequence always produces the same bytes.
    """

    def __init__(self, title: str | None = None) -> None:
        self._blocks: list[str] = []
        if title:
            self._blocks.append(f"# {title}")

    # -- block builders (chainable) --------------------------------------

    def heading(self, text: str, level: int = 2) -> "Report":
        if not 1 <= level <= 6:
            raise ValueError(f"heading level must be 1-6, got {level}")
        self._blocks.append(f"{'#' * level} {text}")
        return self

    def paragraph(self, text: str) -> "Report":
        self._blocks.append(text)
        return self

    def bullets(self, items: Iterable[str]) -> "Report":
        items = list(items)
        if items:
            self._blocks.append("\n".join(f"- {item}" for item in items))
        return self

    def stats(self, values: Mapping[str, Any]) -> "Report":
        """A two-column label/value table from a statistics mapping."""
        from tabulate import tabulate

        rows = [(_esc(label), _fmt_stat(value)) for label, value in values.items()]
        # "github" pipe format: a real GFM table mdformat can parse and
        # normalize (tabulate's default plain format renders as setext-style
        # text, which mdformat would mangle into a horizontal rule).
        self._blocks.append(tabulate(rows, headers=["statistic", "value"],
                                     tablefmt="github"))
        return self

    def table(self, frame: "pandas.DataFrame") -> "Report":  # noqa: F821
        """Render a DataFrame as a markdown table (empty frame -> 'none')."""
        if frame.empty:
            self._blocks.append("- none")
            return self
        # Escape pipes in string cells first (to_markdown does not), then
        # render; mdformat normalizes the result.
        safe = frame.copy()
        for col in safe.columns:
            if safe[col].dtype == object:
                safe[col] = safe[col].map(lambda v: _esc(str(v)) if isinstance(v, str) else v)
        self._blocks.append(safe.to_markdown(index=False))
        return self

    def figure(self, path: str | Path, caption: str = "") -> "Report":
        """Embed an image (chart PNG) by path relative to the report file.

        A missing file warns on stderr but does not abort: some figures (the
        frame gallery, for one) are deliberately git-ignored, so a broken
        link in a fresh clone is expected rather than an error.
        """
        path = Path(path)
        if not path.exists():
            print(f"warning: figure not found: {path}", file=sys.stderr)
        self._blocks.append(f"![{caption}]({path})")
        return self

    # -- rendering ---------------------------------------------------------

    def render(self) -> str:
        """Assemble the blocks into canonical GFM markdown."""
        text = "\n\n".join(self._blocks) + "\n"
        return mdformat.text(text, extensions=_MD_EXTENSIONS)

    def write(self, path: str | Path) -> Path:
        """Render and write the report, creating parent directories."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.render())
        return path