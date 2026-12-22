#!/usr/bin/env python3
"""Top-level runner: ensure the canonical DB exists, then run every workstream
experiment in order, fail fast.

PLAN.md §4.1: "A top-level runner executes the workstreams in order and fails
fast on the first error." Each experiment is independently runnable too:

    uv run python -m experiments.reintegration.run

The canonical DB is an *artifact*, not something a connection may conjure:
``ai_tells_analysis.db.connect()`` refuses to open a union of the sources and
raises ``FileNotFoundError`` when the export is missing. Creating or reusing
that artifact is this runner's job, done once before any experiment opens a
connection (see :func:`ensure_canonical_db`). Experiments still never
re-derive it.

Usage (from anywhere):
    uv run python analysis/run_all.py                 # export if needed, run all
    uv run python analysis/run_all.py --write         # same, exporting when absent
    uv run python analysis/run_all.py data_quality    # subset, in the order given
"""

from __future__ import annotations

import argparse
import runpy
import sqlite3
import sys
import time
from pathlib import Path

ANALYSIS_DIR = Path(__file__).resolve().parent
# Ensure the analysis/ directory itself is importable so `-m experiments...`
# resolves; ai_tells_analysis comes from the editable install (analysis/pyproject.toml).
if str(ANALYSIS_DIR) not in sys.path:
    sys.path.insert(0, str(ANALYSIS_DIR))

from ai_tells_analysis import db  # noqa: E402  (after the path setup above)

#: Execution order (analysis/PLAN.md §5). The frame-level workstream is
#: optional and not in the default chain.
EXPERIMENTS = [
    ("reintegration", "experiments.reintegration.run"),
    ("data_quality", "experiments.data_quality.run"),
]


def _canonical_row_count(path: Path) -> int:
    """Rows in an existing canonical DB, or None if it is not a readable export.

    Opens the file directly rather than through :func:`db.connect`: this runs
    before the artifact is trusted, so a corrupt or schema-less file must read
    as "not usable" instead of raising out of the bootstrap.
    """
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return con.execute(
                f"SELECT COUNT(*) FROM {db.CANONICAL_TABLE}").fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error:
        return None


def ensure_canonical_db(*, write: bool = False) -> tuple[bool, int | None]:
    """Make the canonical DB available for reading; report what happened.

    Three cases, in order:

    1. The export already exists **and** reads back with rows — reuse it as-is.
       Nothing is rebuilt: the re-integration is a one-off, and silently
       regenerating would mask a hand-edited or partially written artifact.
    2. It is missing (or present but unreadable/empty) — rebuild it from the
       source DBs through :func:`ai_tells_analysis.db.export_canonical_db`,
       which applies the canonical filter rules and reuses the repo's
       ``src.database.Database`` schema. With ``write=False`` this stays a dry
       run and returns without touching disk, so the experiments below then
       fail loudly instead of reading an artifact nobody created.
    3. The sources are missing — nothing to rebuild from; return and let the
       re-integration experiment report it (it is the workstream that owns the
       source-DB checks).

    Returns ``(rebuilt, rows)``: whether a fresh export was written, and the
    row count now on disk (None when there is no usable DB).
    """
    if db.CANONICAL_DB.exists():
        existing = _canonical_row_count(db.CANONICAL_DB)
        if existing:
            print(f"canonical DB present: {db.CANONICAL_DB} "
                  f"({existing:,} rows) — reusing, not rebuilding")
            return False, existing
        why = ("unreadable or has no rows" if existing is None
               else "empty (0 rows)")
        print(f"canonical DB at {db.CANONICAL_DB} is {why} — treating as absent")

    if not (db.PROD_DB.exists() and db.DEV_DB.exists()):
        missing = [str(p) for p in (db.PROD_DB, db.DEV_DB) if not p.exists()]
        print(f"canonical DB absent and source(s) missing ({', '.join(missing)}) — "
              f"run `uv run python analysis/ingest.py` first", file=sys.stderr)
        return False, None

    if not write:
        print("canonical DB absent — dry run: pass --write to export it "
              "(experiments that read it will fail)")
        return False, None

    print(f"canonical DB absent — exporting from {db.PROD_DB.name} + "
          f"{db.DEV_DB.name}")
    dest = db.export_canonical_db(db.CANONICAL_DB, write=True)
    rows = _canonical_row_count(dest)
    if not rows:
        print(f"!!! export produced no readable rows at {dest}", file=sys.stderr)
        return True, None
    print(f"exported canonical DB -> {dest} ({rows:,} rows)")
    return True, rows


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Ensure the canonical DB exists, then run experiments in order.")
    parser.add_argument("--write", action="store_true",
                        help="export the canonical DB when it is missing "
                             "(default: report and let the experiments fail)")
    parser.add_argument("experiments", nargs="*", metavar="EXPERIMENT",
                        help=f"subset to run, in the order given (known: "
                             f"{', '.join(name for name, _ in EXPERIMENTS)})")
    args = parser.parse_args(argv[1:])

    selected = {name: mod for name, mod in EXPERIMENTS}
    order = args.experiments or [name for name, _ in EXPERIMENTS]

    for name in order:
        if name not in selected:
            print(f"unknown experiment: {name}", file=sys.stderr)
            return 2

    ensure_canonical_db(write=args.write)

    for name in order:
        mod = selected[name]
        print(f"\n=== {name} ({mod}) ===", flush=True)
        t0 = time.monotonic()
        # Each experiment parses its own flags, so hand it a clean argv: only
        # the program name. Without this, run_all's own arguments (and the
        # experiment names) leak into the child's argparse and it exits 2.
        saved_argv = sys.argv
        try:
            sys.argv = [mod]
            runpy.run_module(mod, run_name="__main__", alter_sys=False)
            rc = 0
        except SystemExit as e:
            rc = e.code or 0
        except Exception:
            print(f"!!! {name} FAILED — aborting (fail fast)", file=sys.stderr)
            raise
        finally:
            sys.argv = saved_argv
        dt = time.monotonic() - t0
        if rc != 0:
            print(f"!!! {name} exited {rc} — aborting (fail fast)", file=sys.stderr)
            return rc
        print(f"=== {name} ok ({dt:.1f}s) ===", flush=True)
    print("\nall experiments completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
