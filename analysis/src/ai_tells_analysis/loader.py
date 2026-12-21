"""Data loader: the only place raw SQL lives (layer 1).

Exposes small, named query functions that each return a pandas DataFrame.
Everything downstream (the data layer in ``data.py``, the experiments) goes
through these — no experiment writes SQL of its own.

Design rules:
- One function per question, named for the question ("rows", "daily_counts",
  "gaps"), not for the SQL it happens to contain.
- Every function returns a DataFrame with predictable columns and dtypes;
  timestamps are tz-aware UTC.
- The canonical dataset (union of prod + dev, four main providers, stray test
  row dropped) is loaded once per connection and cached on the connection.
"""

from __future__ import annotations

import duckdb
import pandas as pd

from . import db

#: Columns every row-level query returns, in a stable order.
ROW_COLUMNS = [
    "id", "reference_time", "model_name", "provider_family", "time_guess",
    "inference_failure", "captured_image_filename", "parsed_time",
    "guessed_offset_minutes", "is_accurate", "webcam_model", "clock_model",
    "source_db",
]


def connect() -> duckdb.DuckDBPyConnection:
    """Open a connection with the canonical dataset loaded (see db.connect)."""
    return db.connect()


def rows(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """The full canonical dataset as a DataFrame, one row per inference."""
    cols = ", ".join(ROW_COLUMNS)
    return con.sql(f"SELECT {cols} FROM {db.CANONICAL_TABLE} ORDER BY reference_time").df()


def provider_counts(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Per-provider row counts, failure counts, and accuracy."""
    return con.sql(f"""
        SELECT provider_family,
               COUNT(*) AS n,
               SUM(inference_failure)::INT AS failures,
               AVG(is_accurate) AS accuracy,
               MIN(reference_time) AS first_ts,
               MAX(reference_time) AS last_ts
        FROM {db.CANONICAL_TABLE}
        GROUP BY provider_family
        ORDER BY n DESC, provider_family
    """).df()


def daily_counts(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Row counts per (day, provider), long format."""
    return con.sql(f"""
        SELECT CAST(reference_time AS DATE) AS day, provider_family, COUNT(*) AS n
        FROM {db.CANONICAL_TABLE}
        GROUP BY 1, 2
        ORDER BY 1, 2
    """).df()


def gaps(con: duckdb.DuckDBPyConnection, min_minutes: float = 90.0) -> pd.DataFrame:
    """Gaps longer than ``min_minutes`` between consecutive rows of a provider.

    Columns: provider_family, gap_start, gap_end, gap_minutes.
    """
    return con.sql(f"""
        WITH ordered AS (
            SELECT provider_family, reference_time,
                   LAG(reference_time) OVER (
                       PARTITION BY provider_family ORDER BY reference_time) AS prev
            FROM {db.CANONICAL_TABLE}
        )
        SELECT provider_family, prev AS gap_start, reference_time AS gap_end,
               epoch(reference_time - prev) / 60.0 AS gap_minutes
        FROM ordered
        WHERE prev IS NOT NULL AND epoch(reference_time - prev) > {min_minutes} * 60
        ORDER BY gap_minutes DESC, provider_family, gap_start
    """).df()


def duplicate_keys(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """(reference_time, provider_family) pairs appearing more than once."""
    return con.sql(f"""
        SELECT reference_time, provider_family, COUNT(*) AS n
        FROM {db.CANONICAL_TABLE}
        GROUP BY 1, 2 HAVING n > 1
        ORDER BY reference_time, provider_family
    """).df()


def integrity_counts(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Single-row frame of dataset-level integrity counters.

    Columns: null_offsets (successful rows missing parsed_time/offset),
    accuracy_mismatches (is_accurate disagrees with |offset| <= 5).
    """
    return con.sql(f"""
        SELECT
            COUNT(*) FILTER (WHERE inference_failure = 0
                              AND (parsed_time IS NULL OR guessed_offset_minutes IS NULL))
                AS null_offsets,
            COUNT(*) FILTER (WHERE is_accurate <> (ABS(guessed_offset_minutes) <= 5))
                AS accuracy_mismatches
        FROM {db.CANONICAL_TABLE}
    """).df()


def failure_counts(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Failed-inference counts per provider."""
    return con.sql(f"""
        SELECT provider_family, COUNT(*) AS failures
        FROM {db.CANONICAL_TABLE}
        WHERE inference_failure = 1
        GROUP BY 1 ORDER BY failures DESC, provider_family
    """).df()


def dropped_rows(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Raw rows excluded by the canonical filters, each labeled with its reason(s).

    Mirrors the two filter rules in :func:`ai_tells_analysis.db.connect`
    (four main providers; image reference required). Columns: source_db, id,
    provider_family, reference_system_time, time_guess, captured_image_filename,
    drop_reasons.
    """
    p = db.paths()
    main_list = ", ".join(f"'{prov}'" for prov in db.MAIN_PROVIDERS)
    return con.sql(f"""
        SELECT source_db, id, provider_family, reference_system_time, time_guess,
               captured_image_filename,
               concat_ws('; ',
                   CASE WHEN provider_family NOT IN ({main_list})
                        THEN 'provider not in main four (' || provider_family || ')'
                       END,
                   CASE WHEN captured_image_filename IS NULL
                        THEN 'no image reference (not a stream capture)'
                       END
               ) AS drop_reasons
        FROM (
            SELECT *, 'prod' AS source_db FROM sqlite_scan('{p.prod_db}', 'inference_results')
            UNION ALL
            SELECT *, 'dev' AS source_db FROM sqlite_scan('{p.dev_db}', 'inference_results')
        )
        WHERE provider_family NOT IN ({main_list}) OR captured_image_filename IS NULL
        ORDER BY reference_system_time
    """).df()


def raw_counts(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Row counts of the two source DBs before filtering (source_db, n)."""
    p = db.paths()
    return con.sql(f"""
        SELECT 'prod' AS source_db, COUNT(*) AS n
        FROM sqlite_scan('{p.prod_db}', 'inference_results')
        UNION ALL
        SELECT 'dev', COUNT(*) FROM sqlite_scan('{p.dev_db}', 'inference_results')
        ORDER BY source_db
    """).df()
