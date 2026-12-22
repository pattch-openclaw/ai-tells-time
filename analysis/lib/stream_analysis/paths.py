"""Where the analysis data lives, and the constants that define its scope.

Nothing here reads or writes anything — these are locations and domain
constants only, so an experiment can import them without pulling in any
data-access code. ``loader`` and ``db_writer`` both depend on this module;
neither is a dependency of the other.

Layout (see analysis/README.md): ``data/backup/`` holds untouched copies from
the Drive backup and is read-only; ``data/ingest/`` holds validated working
copies produced by ``analysis/ingest.py``, plus the canonical export.
"""

from __future__ import annotations

from pathlib import Path

# This file sits at analysis/lib/stream_analysis/paths.py: two levels below
# analysis/, same depth the package had under src/ai_tells_analysis/.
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
