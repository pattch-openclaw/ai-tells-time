"""Unit tests for the loader layer (layer 1: basic SQL -> DataFrames).

Run from the analysis/ directory:
    .venv/bin/python -m pytest tests/test_loader.py
"""

from __future__ import annotations

import pandas as pd
import pytest

from ai_tells_analysis import loader


@pytest.fixture
def con(synthetic_dbs):
    return loader.connect()


def test_rows_returns_full_canonical_dataset(con, synthetic_dbs):
    _, expected = synthetic_dbs
    df = loader.rows(con)
    assert len(df) == expected["kept"]
    assert set(df["provider_family"]) == expected["providers"]
    # stable column contract
    assert list(df.columns) == loader.ROW_COLUMNS
    # ordered by time
    assert df["reference_system_time"].is_monotonic_increasing


def test_rows_drops_stray_and_wrong_provider(con, synthetic_dbs):
    df = loader.rows(con)
    # the stray no-image row and the gpt-test provider are gone
    assert df["captured_image_filename"].notna().all()
    assert "gpt-test" not in set(df["provider_family"])


def test_provider_counts(con, synthetic_dbs):
    df = loader.provider_counts(con)
    assert set(df["provider_family"]) == {"local", "gemini", "openai", "claude"}
    # local has 3 rows in the synthetic set (2 prod + 1 dev)
    local = df[df["provider_family"] == "local"].iloc[0]
    assert int(local["n"]) == 3
    assert int(local["failures"]) == 0


def test_daily_counts(con, synthetic_dbs):
    df = loader.daily_counts(con)
    assert set(df.columns) == {"day", "provider_family", "n"}
    assert df["n"].sum() == len(loader.rows(con))


def test_gaps_finds_large_gap(con, synthetic_dbs):
    # Synthetic data has no gap > 90 min, so the default threshold finds none.
    assert loader.gaps(con).empty
    # A tiny threshold surfaces the between-row intervals instead.
    gaps = loader.gaps(con, min_minutes=0.5)
    assert not gaps.empty
    assert (gaps["gap_minutes"] > 0.5).all()
    assert set(gaps.columns) == {"provider_family", "gap_start", "gap_end", "gap_minutes"}


def test_duplicate_keys_empty_on_clean_data(con, synthetic_dbs):
    assert loader.duplicate_keys(con).empty


def test_duplicate_images_empty_on_clean_data(con, synthetic_dbs):
    assert loader.duplicate_images(con).empty


def test_duplicate_images_detects_repeat_inference():
    # The synthetic corpus is clean; build a minimal connection to exercise
    # the detection path directly.
    import sqlite3

    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE inferences "
                "(provider_family TEXT, captured_image_filename TEXT)")
    con.executemany("INSERT INTO inferences VALUES (?, ?)", [
        ("local", "a.png"), ("local", "a.png"), ("gemini", "a.png"),
    ])
    df = loader.duplicate_images(con)
    assert len(df) == 1
    assert df.iloc[0]["provider_family"] == "local"
    assert int(df.iloc[0]["n"]) == 2


def test_integrity_counts(con, synthetic_dbs):
    df = loader.integrity_counts(con)
    assert int(df.iloc[0]["null_offsets"]) == 0
    assert int(df.iloc[0]["accuracy_mismatches"]) == 0


def test_failure_counts(con, synthetic_dbs):
    # No failures in the synthetic set.
    assert loader.failure_counts(con).empty


def test_dropped_rows_labels_reasons(synthetic_dbs):
    df = loader.dropped_rows()
    assert len(df) == 2
    reasons = set(df["drop_reasons"])
    assert any("no image reference" in r for r in reasons)
    assert any("provider not in main four" in r for r in reasons)


def test_raw_counts(synthetic_dbs):
    df = loader.raw_counts()
    assert dict(zip(df["source_db"], df["n"])) == {"prod": 3, "dev": 5}
