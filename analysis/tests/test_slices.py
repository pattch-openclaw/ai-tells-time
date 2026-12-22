"""Unit tests for the loader's basic slices (counts, gaps, integrity checks).

Every function here takes a DataFrame from :mod:`stream_analysis.loader` and
derives from it with pandas. The assertions pin both the result and the column
contract the reports depend on. Kept separate from test_loader.py, which covers
the connections and row reads.
"""

from __future__ import annotations

import pandas as pd
import pytest

from stream_analysis import loader, paths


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
    assert db_writer.canonical_row_count() == len(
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
