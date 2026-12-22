"""Data loader: read the canonical dataset into pandas DataFrames (layer 1).

The loader does one thing — **read rows and hand back DataFrames**. It contains
no aggregates, no filters beyond the canonical scope that ``db.connect()``
already applies, and no analysis. Every slice, group-by, or integrity check is
a pandas operation on the returned frame (layer 2, ``ai_tells_analysis.data``).

The rule this enforces: **data loaded after this point is always sliced with
pandas DataFrames.** SQL appears in exactly two places in the analysis package:

* ``db.py`` — opening connections and the one-off canonical export, which must
  express the union of the two source DBs in SQL (an ATTACH + UNION ALL); and
* this module's two row reads (``rows()`` and ``source_rows()``), whose only job
  is to hand back rows.

Anything that counts, groups, joins, or compares belongs above this layer,
where it is written in pandas rather than in a string.

Design rules:
- One function per *read*, named for what it returns — not for a query it
  happens to run.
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

#: Columns every row-level read returns, in a stable order.
ROW_COLUMNS = [
    "id", "reference_system_time", "model_name", "provider_family", "time_guess",
    "inference_failure", "captured_image_filename", "parsed_time",
    "guessed_offset_minutes", "is_accurate", "webcam_model", "clock_model",
    "source_db",
]

#: Timestamp columns parsed to tz-aware UTC on every row-level read.
TIMESTAMP_COLUMNS = ("reference_system_time", "parsed_time")


def _frame(con: sqlite3.Connection, sql: str) -> pd.DataFrame:
    """Run ``sql`` and parse its timestamp columns to tz-aware UTC."""
    df = pd.read_sql(sql, con)
    for col in TIMESTAMP_COLUMNS:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], utc=True, format="ISO8601")
    return df


def connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Open the canonical dataset exposed as ``inferences`` (see db.connect).

    ``db_path`` defaults to the canonical DB's expected location; pass an
    alternate to read a different copy. Raises ``FileNotFoundError`` when the
    DB does not exist — the caller creates the artifact, a connection never
    re-derives it.
    """
    return db.connect(db_path)


def rows(con: sqlite3.Connection) -> pd.DataFrame:
    """The full canonical dataset as one DataFrame, one row per inference.

    This is the loader's whole job: read the rows. Everything derived from them
    — per-provider counts, gaps, duplicate detection, integrity checks — is a
    pandas operation on this frame in :mod:`ai_tells_analysis.data`.
    """
    cols = ", ".join(ROW_COLUMNS)
    return _frame(con, f"SELECT {cols} FROM inferences")


def source_rows(source: str, *, parse_timestamps: bool = True) -> pd.DataFrame:
    """One *source* DB (``"prod"`` or ``"dev"``) as a DataFrame, unfiltered.

    The re-integration workstream characterizes the sources before the canonical
    export exists, so it needs the raw rows too — read here rather than queried
    in the experiment. No filtering is applied: this is the pre-filter view, and
    the canonical scope rules live in :mod:`ai_tells_analysis.data`.

    Pass ``parse_timestamps=False`` to keep ``reference_system_time`` as the raw
    stored string, for checks that inspect the text itself (whether it carries a
    fractional-seconds part) rather than the instant it denotes.

    Raises ``ValueError`` for any source other than the two known ones.
    """
    if source not in ("prod", "dev"):
        raise ValueError(f"unknown source {source!r}; expected 'prod' or 'dev'")
    con = db._source_rows()
    try:
        df = pd.read_sql(f"SELECT * FROM {source}.inference_results", con)
    finally:
        con.close()
    if parse_timestamps:
        for col in TIMESTAMP_COLUMNS:
            if col in df.columns:
                df[col] = pd.to_datetime(df[col], utc=True, format="ISO8601")
    return df
