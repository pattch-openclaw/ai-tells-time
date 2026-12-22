"""Build the canonical DB: the one-off re-integration export.

The only module in the package that **writes**. Everything else reads.

The re-integration is a one-off: it unions the two source DBs, drops rows
outside scope, and exports a single clean SQLite database that every later
workstream reads — no experiment ever re-integrates. This module owns that
export and the source-side counting the inspection report needs to describe it.

It reuses the repo's existing :class:`src.database.Database` abstraction for the
output DB's schema and connections rather than re-implementing them, so the
exported DB is a drop-in for existing tooling.

The canonical filter rules are expressed twice on purpose: once in SQL here
(:data:`_SELECT_CANONICAL`, which the export runs) and once in pandas in
:func:`stream_analysis.loader.in_canonical_scope` (which lets the inspection
report characterize the *sources* with the same rules). ``test_db_writer``
asserts the two agree, so they cannot drift silently.

Source layout (see analysis/README.md): ``data/backup/`` holds untouched copies
from the Drive backup; ``data/ingest/`` holds validated working copies produced
by ``analysis/ingest.py``. The canonical export lands beside them in
``data/ingest/canonical_inference.db`` by default.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from . import loader, paths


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
    WHERE p.provider_family IN ({", ".join("?" for _ in paths.MAIN_PROVIDERS)})
      AND p.captured_image_filename IS NOT NULL  -- drops the stray Aug 6 manual-test row
    ORDER BY p.reference_system_time
"""


def canonical_row_count() -> int:
    """How many rows the re-integration would keep (dry-run count)."""
    con = loader._source_rows()
    try:
        return con.execute(f"SELECT COUNT(*) FROM ({_SELECT_CANONICAL})",
                           paths.MAIN_PROVIDERS).fetchone()[0]
    finally:
        con.close()


def dropped_rows() -> list[sqlite3.Row]:
    """Raw rows excluded by the canonical filters, each labeled with its reason(s).

    Mirrors the two filter rules in :data:`_SELECT_CANONICAL` (four main
    providers; image reference required) so the report explains every exclusion.
    """
    con = loader._source_rows()
    try:
        placeholders = ", ".join("?" for _ in paths.MAIN_PROVIDERS)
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
        """, (*paths.MAIN_PROVIDERS, *paths.MAIN_PROVIDERS, *paths.MAIN_PROVIDERS)).fetchall()
    finally:
        con.close()


def export_canonical_db(dest: Path = paths.CANONICAL_DB, *, write: bool = False) -> Path:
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
        loader._source_rows().close()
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
        src = loader._source_rows()
        try:
            cursor = src.execute(_SELECT_CANONICAL, paths.MAIN_PROVIDERS)
            columns = [d[0] for d in cursor.description]
            placeholders = ", ".join("?" for _ in columns)
            insert_sql = (f"INSERT INTO {paths.CANONICAL_TABLE} ({', '.join(columns)}) "
                          f"VALUES ({placeholders})")
            # executemany over the full result set; ~171k rows, fast enough.
            out._conn.executemany(insert_sql, cursor.fetchall())
            out._conn.commit()
        finally:
            src.close()
    finally:
        out.close()
    return dest
