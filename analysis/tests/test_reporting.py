"""Tests for the shared markdown report helper (ai_tells_analysis.reporting)."""

from __future__ import annotations

import pandas as pd
import pytest

from ai_tells_analysis import reporting


def test_render_is_canonical_and_idempotent():
    report = reporting.Report("Title")
    report.heading("Section")
    report.paragraph("Some prose.")
    report.bullets(["one", "two"])
    rendered = report.render()
    # Rendering an already-rendered document changes nothing (mdformat is
    # a fixed point on its own output) — the idempotence the reports rely on.
    assert reporting.mdformat.text(rendered, extensions=reporting._MD_EXTENSIONS) == rendered


def test_stats_table_formats_values_deterministically():
    report = reporting.Report()
    report.stats({"rows": 1234567, "rate": 0.5, "missing": None, "ok": True})
    rendered = report.render()
    assert "1,234,567" in rendered
    assert "—" in rendered          # None -> em dash
    assert "yes" in rendered        # bool -> yes/no
    # Same input again -> same bytes.
    report2 = reporting.Report()
    report2.stats({"rows": 1234567, "rate": 0.5, "missing": None, "ok": True})
    assert report2.render() == rendered


def test_table_renders_dataframe_and_empty_marker():
    report = reporting.Report()
    report.table(pd.DataFrame({"a": [1, 2], "b": ["x", "y"]}))
    rendered = report.render()
    assert "a" in rendered and "x" in rendered
    assert rendered.count("|") >= 8  # a real pipe table, not prose

    empty = reporting.Report()
    empty.table(pd.DataFrame())
    assert "- none" in empty.render()


def test_figure_embeds_image_and_warns_on_missing(tmp_path, capsys):
    img = tmp_path / "chart.png"
    img.write_bytes(b"\x89PNG fake")
    report = reporting.Report()
    report.figure(img, "A chart")
    assert f"![A chart]({img})" in report.render()

    missing = reporting.Report()
    missing.figure(tmp_path / "nope.png", "Gone")
    missing.render()
    assert "figure not found" in capsys.readouterr().err


def test_pipes_in_labels_and_cells_are_escaped():
    # A literal "|" in free text must not split a pipe-table row.
    report = reporting.Report()
    report.stats({"is_accurate inconsistent with |offset| <= 5": 0})
    rendered = report.render()
    assert "\\|" in rendered

    def unescaped_pipes(line: str) -> int:
        # Count only "|" not preceded by a backslash (column separators).
        return len([m for m in __import__("re").finditer(r"(?<!\\)\|", line)])

    rows = [ln for ln in rendered.splitlines() if ln.startswith("|")]
    assert len({unescaped_pipes(ln) for ln in rows}) == 1

    frame = pd.DataFrame({"text": ["a | b"], "n": [1]})
    report2 = reporting.Report()
    report2.table(frame)
    rows2 = [ln for ln in report2.render().splitlines() if ln.startswith("|")]
    assert len({unescaped_pipes(ln) for ln in rows2}) == 1


def test_heading_level_validated():
    with pytest.raises(ValueError):
        reporting.Report().heading("bad", level=7)


def test_write_creates_parents_and_matches_render(tmp_path):
    report = reporting.Report("T")
    report.heading("H")
    out = tmp_path / "sub" / "dir" / "report.md"
    report.write(out)
    assert out.read_text() == report.render()