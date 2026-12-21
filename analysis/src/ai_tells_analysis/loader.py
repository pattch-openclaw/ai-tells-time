"""Data loader: the only place raw SQL lives (layer 1).

Exposes small, named query functions that each return a pandas DataFrame.
Everything downstream (the data layer in ``data.py``, the experiments) goes
through these — no experiment writes SQL of its own.

Design rules:
- One function per question, named for the question ("rows", "daily_counts",
  "gaps"), not for the SQL it happens to contain.
- Every function returns a DataFrame with predictable columns and dtypes;
  timestamp columns are parsed to tz-aware UTC datetimes (the stored strings
  are ISO-8601 UTC; a handful lack the fractional part).
- The canonical dataset (union of prod + dev, four main providers, stray test
  row dropped) is exposed as ``inferences`` by :func:`ai_tells_analysis.db.connect`.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

from . import db

#: Columns every row-level query returns, in a stable order.
ROW_COLUMNS = [
    "id", "reference_system_time", "model_name", "provider_family", "time_guess",
    "inference_failure", "captured_image_filename", "parsed_time",
    "guessed_offset_minutes", "is_accurate", "webcam_model", "clock_model",
    "source_db",
]


def _df(con: sqlite3.Connection, sql: str, ts_cols: tuple[str, ...] = ()) -> pd.DataFrame:
    """Run ``sql`` and return a DataFrame, parsing ``ts_cols`` to tz-aware UTC."""
    df = pd.read_sql(sql, con)
    for col in ts_cols:
        df[col] = pd.to_datetime(df[col], utc=True, format="ISO8601")
    return df


def connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Open the canonical dataset exposed as ``inferences`` (see db.connect).

    ``db_path`` defaults to the canonical DB's expected location; pass an
    alternate to read a different copy. Raises ``FileNotFoundError`` when the
    DB does not exist.
    """
    return db.connect(db_path)


def rows(con: sqlite3.Connection) -> pd.DataFrame:
    """The full canonical dataset as a DataFrame, one row per inference."""
    cols = ", ".join(ROW_COLUMNS)
    return _df(
        con,
        f"SELECT {cols} FROM inferences ORDER BY reference_system_time",
        ts_cols=("reference_system_time", "parsed_time"),
    )


def provider_counts(con: sqlite3.Connection) -> pd.DataFrame:
    """Per-provider row counts, failure counts, and accuracy."""
    return _df(
        con,
        """
        SELECT provider_family,
               COUNT(*) AS n,
               SUM(inference_failure) AS failures,
               AVG(is_accurate) AS accuracy,
               MIN(reference_system_time) AS first_ts,
               MAX(reference_system_time) AS last_ts
        FROM inferences
        GROUP BY provider_family
        ORDER BY n DESC, provider_family
        """,
        ts_cols=("first_ts", "last_ts"),
    )


def daily_counts(con: sqlite3.Connection) -> pd.DataFrame:
    """Row counts per (day, provider), long format. ``day`` is a naive
    midnight timestamp (UTC calendar day of the capture)."""
    df = _df(
        con,
        """
        SELECT date(reference_system_time) AS day, provider_family, COUNT(*) AS n
        FROM inferences
        GROUP BY 1, 2
        ORDER BY 1, 2
        """,
    )
    df["day"] = pd.to_datetime(df["day"])
    return df


def gaps(con: sqlite3.Connection, min_minutes: float = 90.0) -> pd.DataFrame:
    """Gaps longer than ``min_minutes`` between consecutive rows of a provider.

    Columns: provider_family, gap_start, gap_end, gap_minutes.
    """
    return _df(
        con,
        f"""
        WITH ordered AS (
            SELECT provider_family, reference_system_time,
                   LAG(reference_system_time) OVER (
                       PARTITION BY provider_family ORDER BY reference_system_time) AS prev
            FROM inferences
        )
        SELECT provider_family, prev AS gap_start, reference_system_time AS gap_end,
               (julianday(reference_system_time) - julianday(prev)) * 1440.0 AS gap_minutes
        FROM ordered
        WHERE prev IS NOT NULL
          AND (julianday(reference_system_time) - julianday(prev)) * 1440.0 > {min_minutes}
        ORDER BY gap_minutes DESC, provider_family, gap_start
        """,
        ts_cols=("gap_start", "gap_end"),
    )


def duplicate_keys(con: sqlite3.Connection) -> pd.DataFrame:
    """(reference_system_time, provider_family) pairs appearing more than once."""
    return _df(
        con,
        """
        SELECT reference_system_time, provider_family, COUNT(*) AS n
        FROM inferences
        GROUP BY 1, 2 HAVING n > 1
        ORDER BY reference_system_time, provider_family
        """,
        ts_cols=("reference_system_time",),
    )


def duplicate_images(con: sqlite3.Connection) -> pd.DataFrame:
    """(provider_family, captured_image_filename) pairs appearing more than once.

    A capture is classified once per provider, so this key is unique by design:
    a repeat means the same provider inferred on the same image twice (e.g. a
    retry written alongside the original). Complements :func:`duplicate_keys`,
    which guards the (timestamp, provider) key instead.
    """
    return pd.read_sql(
        """
        SELECT provider_family, captured_image_filename, COUNT(*) AS n
        FROM inferences
        GROUP BY 1, 2 HAVING n > 1
        ORDER BY n DESC, provider_family, captured_image_filename
        """,
        con,
    )


def integrity_counts(con: sqlite3.Connection) -> pd.DataFrame:
    """Single-row frame of dataset-level integrity counters.

    Columns: null_offsets (successful rows missing parsed_time/offset),
    accuracy_mismatches (is_accurate disagrees with |offset| <= 5).
    """
    return pd.read_sql(
        """
        SELECT
            COUNT(CASE WHEN inference_failure = 0
                        AND (parsed_time IS NULL OR guessed_offset_minutes IS NULL)
                       THEN 1 END) AS null_offsets,
            COUNT(CASE WHEN is_accurate <> (ABS(guessed_offset_minutes) <= 5)
                       THEN 1 END) AS accuracy_mismatches
        FROM inferences
        """,
        con,
    )


def failure_counts(con: sqlite3.Connection) -> pd.DataFrame:
    """Failed-inference counts per provider."""
    return pd.read_sql(
        """
        SELECT provider_family, COUNT(*) AS failures
        FROM inferences
        WHERE inference_failure = 1
        GROUP BY 1 ORDER BY failures DESC, provider_family
        """,
        con,
    )


def dropped_rows() -> pd.DataFrame:
    """Raw rows excluded by the canonical filters, each labeled with its reason(s).

    Delegates to :func:`ai_tells_analysis.db.dropped_rows` — one implementation
    of the filter rules (four main providers; image reference required) shared
    with the re-integration report. Columns: source_db, id, provider_family,
    reference_system_time, time_guess, captured_image_filename, drop_reasons.
    """
    df = pd.DataFrame([dict(r) for r in db.dropped_rows()])
    if not df.empty:
        df["reference_system_time"] = pd.to_datetime(
            df["reference_system_time"], utc=True, format="ISO8601")
    return df


def raw_counts() -> pd.DataFrame:
    """Row counts of the two source DBs before filtering (source_db, n)."""
    con = db._source_rows()
    try:
        return pd.read_sql(
            """
            SELECT 'prod' AS source_db, COUNT(*) AS n
            FROM prod.inference_results
            UNION ALL
            SELECT 'dev', COUNT(*) FROM dev.inference_results
            ORDER BY source_db
            """,
            con,
        )
    finally:
        con.close()
