#!/usr/bin/env python3
"""Top-level runner: execute every workstream experiment in order, fail fast.

PLAN.md §4.1: "A top-level runner executes WS0→WS6 in order and fails fast on
the first error." Each experiment is independently runnable too:

    analysis/.venv/bin/python -m experiments.ws0_reintegration.run

Usage (from anywhere):
    analysis/.venv/bin/python analysis/run_all.py [ws0 ws1 ...]   # subset, in order given
"""

from __future__ import annotations

import runpy
import sys
import time
from pathlib import Path

ANALYSIS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ANALYSIS_DIR / "src"))

#: Execution order (PLAN.md §5). WS2 is the outlier gate; WS7 is optional and
#: not in the default chain.
EXPERIMENTS = [
    ("ws0", "experiments.ws0_reintegration.run"),
    ("ws1", "experiments.ws1_data_quality.run"),
    # ("ws2", "experiments.ws2_image_outliers.run"),     # not yet built — the gate
    # ("ws3", "experiments.ws3_leaderboard.run"),        # not yet built
    # ("ws4", "experiments.ws4_error_structure.run"),    # not yet built
    # ("ws5", "experiments.ws5_failure_taxonomy.run"),   # not yet built
    # ("ws6", "experiments.ws6_temporal.run"),           # not yet built
]


def main(argv: list[str]) -> int:
    selected = {name: mod for name, mod in EXPERIMENTS}
    order = argv[1:] or [name for name, _ in EXPERIMENTS]

    for name in order:
        if name not in selected:
            print(f"unknown experiment: {name}", file=sys.stderr)
            return 2
    for name in order:
        mod = selected[name]
        print(f"\n=== {name} ({mod}) ===", flush=True)
        t0 = time.monotonic()
        try:
            runpy.run_module(mod, run_name="__main__", alter_sys=False)
            rc = 0
        except SystemExit as e:
            rc = e.code or 0
        except Exception:
            print(f"!!! {name} FAILED — aborting (fail fast)", file=sys.stderr)
            raise
        dt = time.monotonic() - t0
        if rc != 0:
            print(f"!!! {name} exited {rc} — aborting (fail fast)", file=sys.stderr)
            return rc
        print(f"=== {name} ok ({dt:.1f}s) ===", flush=True)

    _print_data_summary()
    print("\nall experiments completed")
    return 0


def _print_data_summary() -> None:
    """Top-level data summary: what the canonical dataset kept and dropped, and why.

    Reuses WS0's drop-reason logic so the console output and the committed
    report can never drift apart.
    """
    from ai_tells_analysis import db

    con = db.connect()
    kept = con.sql(f"SELECT COUNT(*) FROM {db.CANONICAL_TABLE}").fetchall()[0][0]
    raw = sum(
        con.sql(f"SELECT COUNT(*) FROM sqlite_scan('{p}', 'inference_results')").fetchall()[0][0]
        for p in (db.PROD_DB, db.DEV_DB)
    )

    import runpy
    ws0 = runpy.run_module("experiments.ws0_reintegration.run", run_name="__not_main__")
    dropped = ws0["_dropped_rows"](con)

    print(f"\n=== data summary ===")
    print(f"canonical dataset: {kept:,} rows kept of {raw:,} raw "
          f"({raw - kept:,} dropped)")
    ws0["_print_drop_summary"](dropped)
    print("full detail: analysis/reports/00_reintegration.md")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
