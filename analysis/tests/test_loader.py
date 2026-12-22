"""Unit tests for the loader layer (layer 1: read rows -> DataFrames).

The loader reads; it does not analyze. These tests cover the two reads it
exposes and the column/dtype contract they guarantee — every derived slice is
tested against ``stream_analysis.loader`` slices in test_slices.py.

Run from the analysis/ directory:
    .venv/bin/python -m pytest tests/test_loader.py
"""

from __future__ import annotations

import pandas as pd
import pytest

from stream_analysis import loader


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


def test_rows_drops_stray_and_wrong_provider(con, synthetic_dbs):
    df = loader.rows(con)
    # the stray no-image row and the gpt-test provider are gone
    assert df["captured_image_filename"].notna().all()
    assert "gpt-test" not in set(df["provider_family"])


def test_rows_parses_timestamps_to_utc(con):
    """Timestamp columns arrive tz-aware, so slicing never re-parses strings."""
    df = loader.rows(con)
    for col in loader.TIMESTAMP_COLUMNS:
        assert str(df[col].dtype) == "datetime64[us, UTC]"


def test_rows_is_the_only_read_the_experiments_need(con, synthetic_dbs):
    """One frame carries every column the data layer slices on."""
    df = loader.rows(con)
    needed = {"reference_system_time", "provider_family", "inference_failure",
              "is_accurate", "parsed_time", "guessed_offset_minutes",
              "captured_image_filename"}
    assert needed <= set(df.columns)


def test_source_rows_reads_each_source_unfiltered(synthetic_dbs):
    """The pre-filter view the re-integration workstream characterizes."""
    _, expected = synthetic_dbs
    prod = loader.source_rows("prod")
    dev = loader.source_rows("dev")
    assert len(prod) + len(dev) == expected["kept"] + expected["dropped"]
    # no canonical filtering applied: the stray row and wrong provider survive
    combined = pd.concat([prod, dev])
    assert "gpt-test" in set(combined["provider_family"])


def test_source_rows_can_keep_raw_timestamp_strings(synthetic_dbs):
    """parse_timestamps=False preserves the stored text for format checks."""
    raw = loader.source_rows("dev", parse_timestamps=False)
    parsed = loader.source_rows("dev")
    assert not str(raw["reference_system_time"].dtype).startswith("datetime64")
    assert str(parsed["reference_system_time"].dtype).startswith("datetime64")
    # the raw values are still the stored ISO-8601 strings
    assert raw["reference_system_time"].str.match(r"\d{4}-\d{2}-\d{2}T").all()


def test_source_rows_rejects_unknown_source(synthetic_dbs):
    with pytest.raises(ValueError, match="expected 'prod' or 'dev'"):
        loader.source_rows("staging")
