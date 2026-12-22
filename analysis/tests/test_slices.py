"""Unit tests for the loader's basic slices (counts, gaps, integrity checks).

Every function here takes a DataFrame from :mod:`stream_analysis.loader` and
derives from it with pandas. The assertions pin both the result and the column
contract the reports depend on. Kept separate from test_loader.py, which covers
the connections and row reads.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stream_analysis import loader, metrics, paths


@pytest.fixture
def df(synthetic_dbs):
    """The canonical dataset as one frame."""
    con = loader.connect()
    try:
        return loader.rows(con)
    finally:
        con.close()



@pytest.fixture
def sources(synthetic_dbs):
    """The two source DBs as frames (parsed and raw-timestamp variants)."""
    prod = loader.source_rows("prod")
    dev = loader.source_rows("dev")
    both = pd.concat([prod.assign(source_db="prod"), dev.assign(source_db="dev")],
                     ignore_index=True)
    raw = pd.concat(
        [loader.source_rows(s, parse_timestamps=False).assign(source_db=s)
         for s in ("prod", "dev")], ignore_index=True)
    return prod, dev, both, raw



# --------------------------------------------------------------------------
# Canonical scope

# --------------------------------------------------------------------------


def test_in_canonical_scope_matches_the_export(df):
    """The pandas predicate keeps exactly what the canonical DB contains."""
    assert loader.in_canonical_scope(df).all()



def test_canonical_filters_the_sources(sources):
    _, _, both, _ = sources
    kept = loader.canonical(both)
    assert set(kept["provider_family"]) == set(paths.MAIN_PROVIDERS)
    assert kept["captured_image_filename"].notna().all()
    # 3 prod + 3 clean dev; the stray no-image row and gpt-test are dropped
    assert len(kept) == 6



def test_drop_reasons_labels_each_rule(sources):
    _, _, both, _ = sources
    dropped = both[~loader.in_canonical_scope(both)]
    reasons = loader.drop_reasons(dropped)
    assert len(reasons) == 2
    joined = " ".join(reasons)
    assert "no image reference" in joined
    assert "provider not in main four (gpt-test)" in joined



def test_drop_reasons_is_empty_for_kept_rows(sources):
    _, _, both, _ = sources
    kept = loader.canonical(both)
    assert (loader.drop_reasons(kept) == "").all()



# --------------------------------------------------------------------------
# Summaries

# --------------------------------------------------------------------------


def test_provider_inventory_columns_and_order(df):
    inv = loader.provider_inventory(df)
    assert list(inv.columns) == ["provider_family", "n", "first_ts", "last_ts",
                                 "failures", "accuracy"]
    # ordered by count desc, then name — a stable tiebreaker for equal counts
    assert inv["n"].is_monotonic_decreasing or list(inv["n"]) == sorted(inv["n"], reverse=True)



def test_provider_inventory_counts_match_the_frame(df):
    inv = loader.provider_inventory(df)
    assert int(inv["n"].sum()) == len(df)
    local = inv[inv["provider_family"] == "local"].iloc[0]
    assert int(local["n"]) == 3
    assert int(local["failures"]) == 0



def test_provider_inventory_renders_iso_timestamps(df):
    """The report shows the stored ISO-8601 form, not a datetime repr."""
    inv = loader.provider_inventory(df)
    assert inv["first_ts"].str.startswith("2026-").all()
    assert inv["first_ts"].str.endswith("+00:00").all()



def test_daily_counts_sums_to_the_dataset(df):
    daily = loader.daily_counts(df)
    assert set(daily.columns) == {"day", "provider_family", "n"}
    assert int(daily["n"].sum()) == len(df)



def test_failure_counts_empty_on_clean_data(df):
    assert loader.failure_counts(df).empty



# --------------------------------------------------------------------------
# Integrity checks

# --------------------------------------------------------------------------


def test_duplicate_keys_empty_on_clean_data(df):
    assert loader.duplicate_keys(df).empty



def test_duplicate_images_empty_on_clean_data(df):
    assert loader.duplicate_images(df).empty



def test_duplicate_keys_detects_a_repeat():
    """A repeated (timestamp, provider) key is returned as the offending rows."""
    frame = pd.DataFrame({
        "reference_system_time": pd.to_datetime(
            ["2026-01-01T00:00:00", "2026-01-01T00:00:00", "2026-01-02T00:00:00"],
            utc=True),
        "provider_family": ["local", "local", "gemini"],
    })
    dupes = loader.duplicate_keys(frame)
    assert len(dupes) == 2



def test_duplicate_images_detects_a_repeat_inference():
    """The same provider inferring twice on one image is flagged."""
    frame = pd.DataFrame({
        "provider_family": ["local", "local", "gemini"],
        "captured_image_filename": ["a.png", "a.png", "a.png"],
    })
    dupes = loader.duplicate_images(frame)
    assert len(dupes) == 2
    assert set(dupes["provider_family"]) == {"local"}



def test_integrity_counts_clean_data(df):
    counts = loader.integrity_counts(df).iloc[0]
    assert int(counts["null_offsets"]) == 0
    assert int(counts["accuracy_mismatches"]) == 0



def test_integrity_counts_detects_null_offsets():
    frame = pd.DataFrame({
        "inference_failure": [0, 0],
        "parsed_time": [pd.Timestamp("2026-01-01", tz="UTC"), pd.NaT],
        "guessed_offset_minutes": [1, None],
        "is_accurate": [1, 0],
    })
    assert int(loader.integrity_counts(frame).iloc[0]["null_offsets"]) == 1



def test_integrity_counts_detects_accuracy_mismatch():
    """is_accurate set while |offset| exceeds the ±5 tolerance."""
    frame = pd.DataFrame({
        "inference_failure": [0],
        "parsed_time": [pd.Timestamp("2026-01-01", tz="UTC")],
        "guessed_offset_minutes": [9],
        "is_accurate": [1],
    })
    assert int(loader.integrity_counts(frame).iloc[0]["accuracy_mismatches"]) == 1



# --------------------------------------------------------------------------
# Source inspection (re-integration)

# --------------------------------------------------------------------------


def test_timestamps_without_microseconds_finds_whole_seconds(sources):
    _, _, _, raw = sources
    found = loader.timestamps_without_microseconds(raw)
    assert list(found.columns) == ["source_db", "provider_family", "ts_raw"]
    # every hit is a whole-second timestamp with no fractional part
    assert found["ts_raw"].str.match(r".*T\d{2}:\d{2}:\d{2}\+").all()



def test_timestamps_without_microseconds_needs_the_raw_strings():
    """The check inspects stored text; a parsed frame has none to inspect.

    Parsed timestamps are datetimes, so the format check is only meaningful on
    the ``parse_timestamps=False`` read — documented here so neither side of the
    loader/data boundary can drift into assuming the other's dtype.
    """
    parsed = pd.DataFrame({
        "source_db": ["dev"],
        "provider_family": ["local"],
        "reference_system_time": pd.to_datetime(["2026-01-01T00:00:00"], utc=True),
    })
    with pytest.raises(AttributeError):
        loader.timestamps_without_microseconds(parsed)



def test_seam_overlap_is_zero_for_disjoint_spans(sources):
    prod, dev, _, _ = sources
    assert loader.seam_overlap(prod, dev) == 0



def test_seam_overlap_detects_an_overlapping_key():
    frame = pd.DataFrame({
        "reference_system_time": pd.to_datetime(["2026-01-01T00:00:00"], utc=True),
        "provider_family": ["local"],
    })
    assert loader.seam_overlap(frame, frame) == 1



def test_distinct_image_refs_counts_unique_frames(df):
    assert loader.distinct_image_refs(df) == df["captured_image_filename"].nunique()



# --------------------------------------------------------------------------
# Gaps

# --------------------------------------------------------------------------


def test_gaps_empty_above_the_default_threshold(df):
    """The synthetic corpus has no outage longer than 90 minutes."""
    assert loader.gaps(df).empty



def test_gaps_finds_intervals_at_a_tiny_threshold(df):
    gaps = loader.gaps(df, min_minutes=0.5)
    assert not gaps.empty
    assert (gaps["gap_minutes"] > 0.5).all()
    assert set(gaps.columns) == {"provider_family", "gap_start", "gap_end",
                                 "gap_minutes"}



def test_gaps_are_per_provider_and_ordered(df):
    """Each provider's intervals are measured against its own previous row."""
    gaps = loader.gaps(df, min_minutes=0.0)
    assert not gaps.empty
    assert gaps["gap_minutes"].is_monotonic_decreasing
    # the first row of any provider has no predecessor, so it never appears
    per_provider = df.groupby("provider_family").size()
    for provider, n in per_provider.items():
        assert (gaps["provider_family"] == provider).sum() == n - 1


# --------------------------------------------------------------------------
# The two implementations of the canonical filter must agree
# --------------------------------------------------------------------------

def test_sql_and_pandas_scope_rules_agree(sources):
    """db_writer's SQL export filter and loader's pandas predicate keep the same rows.

    The rules are expressed twice on purpose — SQL for the export, pandas so the
    inspection report can characterize the sources — and this is what stops them
    drifting apart silently.
    """
    from stream_analysis import db_writer

    _, _, both, _ = sources
    kept_by_pandas = loader.canonical(both)
    assert len(kept_by_pandas) + len(both[~loader.in_canonical_scope(both)]) == len(both)

    # The SQL side counts the same rows over the real sources.
    assert loader.canonical_row_count() == len(
        loader.canonical(pd.concat([loader.source_rows("prod"),
                                    loader.source_rows("dev")], ignore_index=True)))


def test_sql_and_pandas_drop_reasons_agree(sources):
    """Both label an excluded row with the same reason."""
    from stream_analysis import db_writer

    _, _, both, _ = sources
    pandas_reasons = loader.drop_reasons(both[~loader.in_canonical_scope(both)])
    sql_rows = db_writer.dropped_rows()
    assert len(sql_rows) == (~loader.in_canonical_scope(both)).sum()
    for sql_row, pandas_reason in zip(sql_rows, pandas_reasons):
        assert sql_row["drop_reasons"] == pandas_reason


# --------------------------------------------------------------------------
# Error metrics, coverage, and image references (data-quality workstream)
# --------------------------------------------------------------------------
# Row-level derivations

# --------------------------------------------------------------------------


def test_with_signed_error_adds_column(df):
    out = metrics.with_signed_error(df)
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
    ok, bad = metrics.successes(df), metrics.failures(df)
    assert len(ok) + len(bad) == len(df)
    assert (ok["inference_failure"] == 0).all()
    assert (bad["inference_failure"] == 1).all()



# --------------------------------------------------------------------------
# Coverage / cadence

# --------------------------------------------------------------------------


def test_daily_pivot_shape_and_fill(df):
    pivot = loader.daily_pivot(loader.daily_counts(df), ["local", "gemini", "openai", "claude"])
    assert list(pivot.columns) == ["local", "gemini", "openai", "claude"]
    assert (pivot >= 0).all().all()
    assert pivot.values.sum() == len(df)



def test_short_days_splits_large_gap_vs_near_full():
    # Two days below cadence: one badly short (large gap), one barely (near-full).
    idx = pd.to_datetime(["2026-08-10", "2026-08-11"])
    pivot = pd.DataFrame(
        {"local": [1440, 1435], "gemini": [100, 288], "openai": [288, 288], "claude": [288, 288]},
        index=idx)
    expected = {"local": 1440, "gemini": 288, "openai": 288, "claude": 288}
    large, near_full = loader.short_days(pivot, expected)
    assert list(large.index) == [idx[0]]      # gemini at 100/288 is a large gap
    assert list(near_full.index) == [idx[1]]  # local missing 5 rows is near-full



def test_worst_miss_identifies_provider_and_day():
    idx = pd.to_datetime(["2026-08-11"])
    near_full = pd.DataFrame({"local": [1435], "gemini": [288], "openai": [288], "claude": [288]},
                             index=idx)
    expected = {"local": 1440, "gemini": 288, "openai": 288, "claude": 288}
    rows, provider, day = loader.worst_miss(near_full, expected)
    assert (rows, provider, day) == (5, "local", "2026-08-11")
    assert loader.worst_miss(near_full.iloc[0:0], expected) is None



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
    out = loader.collapse_gaps(gaps)
    assert len(out) == 1
    assert int(out.iloc[0]["providers"]) == 4
    assert out.iloc[0]["minutes"] == pytest.approx(8542.0)



def test_collapse_gaps_empty_input():
    out = loader.collapse_gaps(pd.DataFrame(columns=["provider_family", "gap_start",
                                                   "gap_end", "gap_minutes"]))
    assert out.empty
    assert list(out.columns) == ["start", "end", "minutes", "providers"]



# --------------------------------------------------------------------------
# Per-provider summaries

# --------------------------------------------------------------------------


def test_provider_summary_counts_and_accuracy(df):
    summary = metrics.provider_summary(df)
    assert set(summary.index) == {"local", "gemini", "openai", "claude"}
    # local has one inaccurate synthetic row (offset 11 > 5), the rest accurate
    assert summary.loc["local", "accuracy"] == pytest.approx(2 / 3)
    for prov in ("gemini", "openai", "claude"):
        assert summary.loc[prov, "accuracy"] == pytest.approx(1.0)
    assert int(summary.loc["local", "n"]) == 3



def test_error_stats_by_provider_columns(df):
    stats = metrics.error_stats_by_provider(df)
    for col in ("n", "mean_abs", "median_abs", "p90_abs",
                "within_1min", "within_2min", "within_5min"):
        assert col in stats.columns
    assert stats["n"].sum() == len(metrics.successes(df))



# --------------------------------------------------------------------------
# Image references

# --------------------------------------------------------------------------


def test_referenced_frames(df):
    refs = loader.referenced_frames(df)
    assert refs  # synthetic rows all have image refs
    assert all(isinstance(r, str) for r in refs)



def test_archive_membership():
    referenced = {"a.png", "b.png", "c.png"}
    archived = {"b.png", "c.png", "d.png"}
    m = loader.archive_membership(referenced, archived)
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
    deg = loader.degenerate_frames(fstats)
    assert set(deg["frame"]) == {"white.png", "black.png", "flat.png"}



def test_degenerate_frames_custom_thresholds(fstats):
    # A very loose threshold flags nothing.
    loose = {"std_lt": 0.0, "frac_extreme_gt": 1.1, "mean_lt": -1.0, "mean_gt": 300.0}
    assert loader.degenerate_frames(fstats, loose).empty



def test_invalid_rows_joins_to_dataset(df, fstats):
    # Point one dataset row at a degenerate frame and check it is invalidated.
    df2 = df.copy()
    df2.loc[df2.index[0], "captured_image_filename"] = "white.png"
    invalid = loader.invalid_rows(df2, fstats)
    assert len(invalid) == 1
    assert invalid.iloc[0]["captured_image_filename"] == "white.png"



def test_invalid_rows_empty_when_no_degenerate(df):
    clean = pd.DataFrame({"frame": ["x.png"], "mean": [100.0], "std": [45.0],
                          "frac_white": [0.0], "frac_black": [0.0]})
    assert loader.invalid_rows(df, clean).empty


# --------------------------------------------------------------------------
# Statistical metrics (scipy-backed)
# --------------------------------------------------------------------------

def test_wilson_interval_matches_scipy():
    """The interval is scipy's Wilson score, not a hand-rolled formula."""
    from scipy import stats

    for k, n in [(0, 10), (5, 10), (45, 100), (99, 100), (86000, 170989)]:
        low, high = metrics.wilson_interval(k, n)
        ci = stats.binomtest(k, n).proportion_ci(method="wilson")
        assert low == pytest.approx(ci.low, abs=1e-12)
        assert high == pytest.approx(ci.high, abs=1e-12)


def test_wilson_interval_handles_extremes():
    """Proportions at 0 and 1 stay in range — the reason Wilson is used at all."""
    low, high = metrics.wilson_interval(0, 10)
    assert low == 0.0
    assert 0.0 < high < 1.0          # not the naive (-0.07, 0.07)

    low, high = metrics.wilson_interval(100, 100)
    assert high == 1.0
    assert 0.9 < low < 1.0


def test_wilson_interval_zero_denominator():
    """n=0 has no information; NaN rather than a division by zero."""
    low, high = metrics.wilson_interval(0, 0)
    assert np.isnan(low) and np.isnan(high)


def test_offset_stats_empty_input():
    stats_out = metrics.offset_stats(pd.Series([], dtype=float))
    assert stats_out["n"] == 0
    assert all(np.isnan(v) for k, v in stats_out.items() if k != "n")


def test_error_stats_by_provider_is_vectorized(df):
    """Same numbers as a per-provider loop, computed with pandas aggregations."""
    ok = metrics.with_signed_error(metrics.successes(df))
    vectorized = metrics.error_stats_by_provider(df).sort_index()

    rows = []
    for provider, grp in ok.groupby("provider_family"):
        s = metrics.offset_stats(grp["signed_error"])
        s["provider_family"] = provider
        rows.append(s)
    looped = pd.DataFrame(rows).set_index("provider_family").sort_index()

    assert list(vectorized.columns) == list(looped.columns)
    for col in looped.columns:
        pd.testing.assert_series_equal(
            vectorized[col], looped[col], check_names=False, rtol=1e-9)
