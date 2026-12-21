"""Unit tests for the data layer (layer 2: pandas slicing, no SQL).

Run from the analysis/ directory:
    .venv/bin/python -m pytest tests/test_data.py
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from ai_tells_analysis import data, loader, metrics


@pytest.fixture
def con(synthetic_dbs):
    return loader.connect()


@pytest.fixture
def df(con):
    return loader.rows(con)


# --------------------------------------------------------------------------
# Row-level derivations
# --------------------------------------------------------------------------

def test_with_signed_error_adds_column(df):
    out = data.with_signed_error(df)
    assert "signed_error" in out.columns
    # synthetic row (see conftest): reference 15:03, parsed 14:54 → -9 min
    row = out[out["time_guess"] == "2:54"].iloc[0]
    assert row["signed_error"] == pytest.approx(-9.0)


def test_circular_signed_error_wraps_at_12_hours():
    """The shared metric wraps on the 720-min clock face (PLAN.md §2)."""
    ref = pd.Series(pd.to_datetime(["2026-08-07 12:00:00+00:00",
                                    "2026-08-07 12:00:00+00:00"]))
    # -2 min stays -2; +718 min raw wraps to -2 (the other side of the face).
    parsed = pd.Series(pd.to_datetime(["2026-08-07 11:58:00+00:00",
                                       "2026-08-07 23:58:00+00:00"]))
    err = metrics.circular_signed_error_minutes(parsed, ref)
    assert err.iloc[0] == pytest.approx(-2.0)
    assert err.iloc[1] == pytest.approx(-2.0)


def test_successes_and_failures_partition(df):
    ok, bad = data.successes(df), data.failures(df)
    assert len(ok) + len(bad) == len(df)
    assert (ok["inference_failure"] == 0).all()
    assert (bad["inference_failure"] == 1).all()


# --------------------------------------------------------------------------
# Coverage / cadence
# --------------------------------------------------------------------------

def test_daily_pivot_shape_and_fill(con):
    pivot = data.daily_pivot(loader.daily_counts(con), ["local", "gemini", "openai", "claude"])
    assert list(pivot.columns) == ["local", "gemini", "openai", "claude"]
    assert (pivot >= 0).all().all()
    assert pivot.values.sum() == len(loader.rows(con))


def test_short_days_splits_large_gap_vs_near_full():
    # Two days below cadence: one badly short (large gap), one barely (near-full).
    idx = pd.to_datetime(["2026-08-10", "2026-08-11"])
    pivot = pd.DataFrame(
        {"local": [1440, 1435], "gemini": [100, 288], "openai": [288, 288], "claude": [288, 288]},
        index=idx)
    expected = {"local": 1440, "gemini": 288, "openai": 288, "claude": 288}
    large, near_full = data.short_days(pivot, expected)
    assert list(large.index) == [idx[0]]      # gemini at 100/288 is a large gap
    assert list(near_full.index) == [idx[1]]  # local missing 5 rows is near-full


def test_worst_miss_identifies_provider_and_day():
    idx = pd.to_datetime(["2026-08-11"])
    near_full = pd.DataFrame({"local": [1435], "gemini": [288], "openai": [288], "claude": [288]},
                             index=idx)
    expected = {"local": 1440, "gemini": 288, "openai": 288, "claude": 288}
    rows, provider, day = data.worst_miss(near_full, expected)
    assert (rows, provider, day) == (5, "local", "2026-08-11")
    assert data.worst_miss(near_full.iloc[0:0], expected) is None


# --------------------------------------------------------------------------
# Gaps
# --------------------------------------------------------------------------

def test_collapse_gaps_merges_providers_of_one_outage():
    # Four providers, same outage window, slightly different start/end times.
    gaps = pd.DataFrame({
        "provider_family": ["local", "gemini", "openai", "claude"],
        "gap_start": pd.to_datetime([
            "2026-08-30 18:49:00+00:00", "2026-08-30 18:48:00+00:00",
            "2026-08-30 18:48:00+00:00", "2026-08-30 18:48:00+00:00"]),
        "gap_end": pd.to_datetime([
            "2026-09-05 17:10:05+00:00", "2026-09-05 17:10:05+00:00",
            "2026-09-05 17:10:05+00:00", "2026-09-05 17:10:05+00:00"]),
        "gap_minutes": [8541.0, 8542.0, 8542.0, 8542.0],
    })
    out = data.collapse_gaps(gaps)
    assert len(out) == 1
    assert int(out.iloc[0]["providers"]) == 4
    assert out.iloc[0]["minutes"] == pytest.approx(8542.0)


def test_collapse_gaps_empty_input():
    out = data.collapse_gaps(pd.DataFrame(columns=["provider_family", "gap_start",
                                                   "gap_end", "gap_minutes"]))
    assert out.empty
    assert list(out.columns) == ["start", "end", "minutes", "providers"]


# --------------------------------------------------------------------------
# Per-provider summaries
# --------------------------------------------------------------------------

def test_provider_summary_counts_and_accuracy(df):
    summary = data.provider_summary(df)
    assert set(summary.index) == {"local", "gemini", "openai", "claude"}
    # local has one inaccurate synthetic row (offset 11 > 5), the rest accurate
    assert summary.loc["local", "accuracy"] == pytest.approx(2 / 3)
    for prov in ("gemini", "openai", "claude"):
        assert summary.loc[prov, "accuracy"] == pytest.approx(1.0)
    assert int(summary.loc["local", "n"]) == 3


def test_error_stats_by_provider_columns(df):
    stats = data.error_stats_by_provider(df)
    for col in ("n", "mean_abs", "median_abs", "p90_abs",
                "within_1min", "within_2min", "within_5min"):
        assert col in stats.columns
    assert stats["n"].sum() == len(data.successes(df))


# --------------------------------------------------------------------------
# Image references
# --------------------------------------------------------------------------

def test_referenced_frames(df):
    refs = data.referenced_frames(df)
    assert refs  # synthetic rows all have image refs
    assert all(isinstance(r, str) for r in refs)


def test_archive_membership():
    referenced = {"a.png", "b.png", "c.png"}
    archived = {"b.png", "c.png", "d.png"}
    m = data.archive_membership(referenced, archived)
    assert m["missing"] == {"a.png"}
    assert m["unreferenced"] == {"d.png"}


# --------------------------------------------------------------------------
# Degenerate-frame screen
# --------------------------------------------------------------------------

@pytest.fixture
def fstats():
    return pd.DataFrame({
        "frame": ["ok1.png", "ok2.png", "white.png", "black.png", "flat.png"],
        "mean": [100.0, 105.0, 250.0, 5.0, 100.0],
        "std": [45.0, 48.0, 1.0, 2.0, 3.0],
        "frac_white": [0.0, 0.0, 0.99, 0.0, 0.0],
        "frac_black": [0.0, 0.0, 0.0, 0.99, 0.0],
    })


def test_degenerate_frames_flags(fstats):
    deg = data.degenerate_frames(fstats)
    assert set(deg["frame"]) == {"white.png", "black.png", "flat.png"}


def test_degenerate_frames_custom_thresholds(fstats):
    # A very loose threshold flags nothing.
    loose = {"std_lt": 0.0, "frac_extreme_gt": 1.1, "mean_lt": -1.0, "mean_gt": 300.0}
    assert data.degenerate_frames(fstats, loose).empty


def test_invalid_rows_joins_to_dataset(df, fstats):
    # Point one dataset row at a degenerate frame and check it is invalidated.
    df2 = df.copy()
    df2.loc[df2.index[0], "captured_image_filename"] = "white.png"
    invalid = data.invalid_rows(df2, fstats)
    assert len(invalid) == 1
    assert invalid.iloc[0]["captured_image_filename"] == "white.png"


def test_invalid_rows_empty_when_no_degenerate(df):
    clean = pd.DataFrame({"frame": ["x.png"], "mean": [100.0], "std": [45.0],
                          "frac_white": [0.0], "frac_black": [0.0]})
    assert data.invalid_rows(df, clean).empty
