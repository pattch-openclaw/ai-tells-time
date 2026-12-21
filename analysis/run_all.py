#!/usr/bin/env python3
"""Top-level runner: execute every workstream experiment in order, fail fast.

PLAN.md §4.1: "A top-level runner executes the workstreams in order and fails
fast on the first error." Each experiment is independently runnable too:

    uv run python -m experiments.reintegration.run

Usage (from anywhere):
    uv run python analysis/run_all.py [reintegration ...]   # subset, in order given
"""

from __future__ import annotations

import runpy
import sys
import time
from pathlib import Path

ANALYSIS_DIR = Path(__file__).resolve().parent
# Ensure the analysis/ directory itself is importable so `-m experiments...`
# resolves; ai_tells_analysis comes from the editable install (analysis/pyproject.toml).
if str(ANALYSIS_DIR) not in sys.path:
    sys.path.insert(0, str(ANALYSIS_DIR))

#: Execution order (analysis/PLAN.md §5). The frame-level workstream is
#: optional and not in the default chain.
EXPERIMENTS = [
    ("reintegration", "experiments.reintegration.run"),
    # ("data_quality", "experiments.data_quality.run"),   # not yet built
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
    print("\nall experiments completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
