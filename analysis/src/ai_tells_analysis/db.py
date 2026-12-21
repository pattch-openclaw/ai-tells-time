"""DuckDB connections and the canonical loader for the re-integrated dataset.

Every experiment starts here (PLAN.md §4.1). The canonical dataset is the union
of ``data/ingest/prod_inference.db`` and ``data/ingest/dev_inference.db``,
restricted to the four main providers, with the stray manual-test row dropped
(WS0 rules; see analysis/PLAN.md §3 WS0).

The two SQLite DBs are queried directly through DuckDB's sqlite scanner — no
conversion step. The union view is materialized once per process into a real
DuckDB table so downstream queries (and any future Parquet export) are cheap.

Path resolution goes through :func:`paths` so tests can redirect the library at
synthetic DBs without monkeypatching module-level constants that SQL strings
have already captured.
"""

from __future__ import annotations

import duckdb
from dataclasses import dataclass
from pathlib import Path

ANALYSIS_DIR = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Paths:
    """Filesystem locations the library reads from / writes to."""
    ingest_dir: Path
    reports_dir: Path

    @property
    def prod_db(self) -> Path:
        return self.ingest_dir / "prod_inference.db"

    @property
    def dev_db(self) -> Path:
        return self.ingest_dir / "dev_inference.db"


#: The only providers in analysis scope (PLAN.md §1/§3 WS0).
MAIN_PROVIDERS = ("local", "gemini", "openai", "claude")

#: Canonical table name for the re-integrated dataset.
CANONICAL_TABLE = "inferences"

#: Process-wide override used by tests; None means "use the real layout".
_PATHS_OVERRIDE: Paths | None = None


def paths() -> Paths:
    """Resolve the current filesystem layout (override-aware)."""
    if _PATHS_OVERRIDE is not None:
        return _PATHS_OVERRIDE
    return Paths(ingest_dir=ANALYSIS_DIR / "data" / "ingest",
                 reports_dir=ANALYSIS_DIR / "reports")


def set_paths_override(p: Paths | None) -> None:
    """Point the library at alternate locations (tests); None restores defaults."""
    global _PATHS_OVERRIDE
    _PATHS_OVERRIDE = p


# Kept as module attributes for backward compatibility with earlier code.
INGEST_DIR = ANALYSIS_DIR / "data" / "ingest"
REPORTS_DIR = ANALYSIS_DIR / "reports"
PROD_DB = INGEST_DIR / "prod_inference.db"
DEV_DB = INGEST_DIR / "dev_inference.db"


def _union_sql(p: Paths) -> str:
    return f"""
CREATE OR REPLACE TABLE {CANONICAL_TABLE} AS
WITH combined AS (
    SELECT *, 'prod' AS source_db FROM sqlite_scan('{p.prod_db}', 'inference_results')
    UNION ALL
    SELECT *, 'dev'  AS source_db FROM sqlite_scan('{p.dev_db}', 'inference_results')
)
SELECT
    id,
    reference_system_time::TIMESTAMPTZ AS reference_time,
    model_name,
    provider_family,
    time_guess,
    inference_failure,
    captured_image_filename,
    parsed_time::TIMESTAMPTZ                          AS parsed_time,
    guessed_offset_minutes,
    is_accurate,
    webcam_model,
    clock_model,
    source_db
FROM combined
WHERE provider_family IN (SELECT unnest($main_providers))
  AND captured_image_filename IS NOT NULL  -- drops the stray Aug 6 manual-test row
"""


def connect() -> duckdb.DuckDBPyConnection:
    """Return an in-memory DuckDB connection with the canonical dataset loaded.

    Idempotent and side-effect-free on disk: the source SQLite files are only
    ever read. Re-running regenerates the same table deterministically.
    """
    con = duckdb.connect()
    con.execute("SET timezone='UTC'")
    con.execute(_union_sql(paths()), {"main_providers": list(MAIN_PROVIDERS)})
    return con


def load_canonical() -> "pandas.DataFrame":  # noqa: F821 — pandas optional at import time
    """Convenience: the canonical dataset as a DataFrame."""
    return connect().sql(f"SELECT * FROM {CANONICAL_TABLE} ORDER BY reference_time").df()
