"""Canonical dataset access for the analysis project.

The re-integration is a **one-off**: it unions the two source DBs, drops
rows outside scope, and exports a single clean SQLite database that every later
workstream reads — no experiment ever re-integrates. This module owns both ends:

* :func:`export_canonical_db` — the one-off export (dry-run by default; writes
  only with ``--write``). Reuses the repo's existing :class:`src.database.Database`
  abstraction for the output DB's schema/connections rather than re-implementing it.
* :func:`connect` — read access for experiments: a stdlib ``sqlite3`` connection
  (the same driver :class:`src.database.Database` uses — no second query engine)
  exposing the canonical dataset as ``inferences``, over the exported DB or,
  until it exists, over the two source DBs.

Source layout (see analysis/README.md): ``data/backup/`` holds untouched copies
from the Drive backup; ``data/ingest/`` holds validated working copies produced
by ``analysis/ingest.py``. The canonical export lands beside them in
``data/ingest/canonical_inference.db`` by default.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

ANALYSIS_DIR = Path(__file__).resolve().parents[2]
INGEST_DIR = ANALYSIS_DIR / "data" / "ingest"
REPORTS_DIR = ANALYSIS_DIR / "reports"

PROD_DB = INGEST_DIR / "prod_inference.db"
DEV_DB = INGEST_DIR / "dev_inference.db"

#: The one-off re-integration output: a single clean SQLite DB every later
#: workstream reads. Sits beside the other ingest DB instances.
CANONICAL_DB = INGEST_DIR / "canonical_inference.db"

#: The only providers in analysis scope (analysis/PLAN.md §1/§3).
MAIN_PROVIDERS = ("local", "gemini", "openai", "claude")

#: Table name inside the exported canonical DB — matches the schema that
#: src.database.Database creates, so the export is a drop-in for that class.
CANONICAL_TABLE = "inference_results"


# --------------------------------------------------------------------------
# One-off re-integration / export
# --------------------------------------------------------------------------

def _source_rows() -> sqlite3.Connection:
    """Open a connection that sees both source DBs as one database.

    Uses SQLite's ATTACH so the union is expressed in SQL, not Python loops,
    without materializing anything until export time. The connection is put in
    ``query_only`` mode: reads proceed, writes to the attached sources are
    refused (plain ATTACH + query_only rather than ``mode=ro`` URI attaches,
    which not every SQLite build honours).
    """
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("ATTACH DATABASE ? AS prod", (str(PROD_DB),))
    con.execute("ATTACH DATABASE ? AS dev", (str(DEV_DB),))
    con.execute("PRAGMA query_only=ON")
    return con


_SELECT_CANONICAL = f"""
    SELECT
        p.reference_system_time, p.model_name, p.provider_family, p.time_guess,
        p.inference_failure, p.captured_image_filename, p.parsed_time,
        p.guessed_offset_minutes, p.is_accurate, p.webcam_model, p.clock_model,
        p.created_at
    FROM (
        SELECT * FROM prod.inference_results
        UNION ALL
        SELECT * FROM dev.inference_results
    ) p
    WHERE p.provider_family IN ({", ".join("?" for _ in MAIN_PROVIDERS)})
      AND p.captured_image_filename IS NOT NULL  -- drops the stray Aug 6 manual-test row
    ORDER BY p.reference_system_time
"""


def canonical_row_count() -> int:
    """How many rows the re-integration would keep (dry-run count)."""
    con = _source_rows()
    try:
        return con.execute(f"SELECT COUNT(*) FROM ({_SELECT_CANONICAL})",
                           MAIN_PROVIDERS).fetchone()[0]
    finally:
        con.close()


def dropped_rows() -> list[sqlite3.Row]:
    """Raw rows excluded by the canonical filters, each labeled with its reason(s).

    Mirrors the two filter rules in :data:`_SELECT_CANONICAL` (four main
    providers; image reference required) so the report explains every exclusion.
    """
    con = _source_rows()
    try:
        placeholders = ", ".join("?" for _ in MAIN_PROVIDERS)
        return con.execute(f"""
            SELECT source_db, id, provider_family, reference_system_time, time_guess,
                   captured_image_filename,
                   CASE
                       WHEN provider_family NOT IN ({placeholders})
                            AND captured_image_filename IS NULL
                           THEN 'provider not in main four (' || provider_family || '); '
                                || 'no image reference (not a stream capture)'
                       WHEN provider_family NOT IN ({placeholders})
                           THEN 'provider not in main four (' || provider_family || ')'
                       ELSE 'no image reference (not a stream capture)'
                   END AS drop_reasons
            FROM (
                SELECT *, 'prod' AS source_db FROM prod.inference_results
                UNION ALL
                SELECT *, 'dev' AS source_db FROM dev.inference_results
            )
            WHERE provider_family NOT IN ({placeholders}) OR captured_image_filename IS NULL
            ORDER BY reference_system_time
        """, (*MAIN_PROVIDERS, *MAIN_PROVIDERS, *MAIN_PROVIDERS)).fetchall()
    finally:
        con.close()


def export_canonical_db(dest: Path = CANONICAL_DB, *, write: bool = False) -> Path:
    """One-off re-integration: write the clean canonical DB to ``dest``.

    Reuses the repo's :class:`src.database.Database` for the output schema and
    connection handling (same ``inference_results`` table, same indexes), so the
    exported DB is a drop-in for existing tooling. Idempotent: re-running with
    ``write=True`` rebuilds the file from the sources.

    With ``write=False`` (the default) this is a **dry run**: it validates the
    sources and returns the destination path without touching disk.
    """
    if not write:
        # Dry run: confirm the sources are readable and report what would land.
        _source_rows().close()
        return dest

    # Imported lazily: the export is a one-off, and this keeps the analysis
    # library importable even where the repo root isn't installed (the editable
    # installs of analysis/ and the repo root make `src.database` resolvable
    # without any sys.path manipulation).
    from src.database import Database

    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()  # rebuild from sources; never merge into an existing file

    out = Database(dest)  # creates the schema + indexes
    try:
        src = _source_rows()
        try:
            cursor = src.execute(_SELECT_CANONICAL, MAIN_PROVIDERS)
            columns = [d[0] for d in cursor.description]
            placeholders = ", ".join("?" for _ in columns)
            insert_sql = (f"INSERT INTO {CANONICAL_TABLE} ({', '.join(columns)}) "
                          f"VALUES ({placeholders})")
            # executemany over the full result set; ~171k rows, fast enough.
            out._conn.executemany(insert_sql, cursor.fetchall())
            out._conn.commit()
        finally:
            src.close()
    finally:
        out.close()
    return dest


# --------------------------------------------------------------------------
# Read access for experiments
# --------------------------------------------------------------------------

def connect() -> sqlite3.Connection:
    """Return a read-only ``sqlite3`` connection exposing the canonical dataset
    as ``inferences``.

    Reads the exported canonical DB when it exists (the normal case after the
    one-off export); otherwise falls back to unioning the two source DBs so the
    experiments still run before the export has been performed. Side-effect-free
    on disk either way: the canonical DB is opened read-only (``mode=ro`` URI),
    and the fallback path attaches the sources plain but sets
    ``PRAGMA query_only=ON`` so no write can land on them.
    """
    if CANONICAL_DB.exists():
        con = sqlite3.connect(f"file:{CANONICAL_DB}?mode=ro", uri=True)
        con.execute(
            f"CREATE TEMP VIEW inferences AS "
            f"SELECT *, 'canonical' AS source_db FROM {CANONICAL_TABLE}"
        )
        return con

    con = sqlite3.connect(":memory:")
    con.execute("ATTACH DATABASE ? AS prod", (str(PROD_DB),))
    con.execute("ATTACH DATABASE ? AS dev", (str(DEV_DB),))
    # A view cannot span attached databases, so materialize the filtered union
    # into a temp table (same set-operation semantics, one small copy). Must
    # happen before query_only is set, which then blocks every write path.
    con.execute(
        f"""
        CREATE TEMP TABLE inferences AS
        SELECT * FROM (
            SELECT *, 'prod' AS source_db FROM prod.{CANONICAL_TABLE}
            UNION ALL
            SELECT *, 'dev'  AS source_db FROM dev.{CANONICAL_TABLE}
        )
        WHERE provider_family IN ({", ".join("?" for _ in MAIN_PROVIDERS)})
          AND captured_image_filename IS NOT NULL
        """,
        list(MAIN_PROVIDERS),
    )
    con.execute("PRAGMA query_only=ON")
    return con
