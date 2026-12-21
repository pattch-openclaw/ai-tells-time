"""WS0 — Data re-integration (PLAN.md §3).

The real deliverable of WS0 is a **clean canonical DB** that every later
workstream reads, so no experiment ever re-integrates: this script unions
prod_inference.db + dev_inference.db, runs the manual-inspection checklist,
writes analysis/reports/00_reintegration.md, and (with --write) exports the
re-integrated dataset to analysis/data/ingest/canonical_inference.db via the
repo's existing src.database.Database abstraction.

Without --write this is a dry run: the report is generated exactly as usual,
but nothing is written to the canonical DB location.

Run:  analysis/.venv/bin/python -m experiments.ws0_reintegration.run [--write]
      (from the analysis/ directory)
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai_tells_analysis import db  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true",
                        help="export the canonical DB (default: dry run, report only)")
    parser.add_argument("--dest", type=Path, default=db.CANONICAL_DB,
                        help=f"canonical DB destination (default: {db.CANONICAL_DB})")
    args = parser.parse_args(argv)

    con = db.connect()
    lines: list[str] = ["# WS0 — Re-integration inspection log", ""]

    # --- row accounting -------------------------------------------------
    src = db._source_rows()
    try:
        total_prod = src.execute("SELECT COUNT(*) FROM prod.inference_results").fetchone()[0]
        total_dev = src.execute("SELECT COUNT(*) FROM dev.inference_results").fetchone()[0]
    finally:
        src.close()
    kept = db.canonical_row_count()

    lines += [
        "## Row accounting",
        "",
        f"- prod rows: {total_prod:,}",
        f"- dev rows: {total_dev:,}",
        f"- canonical (kept): {kept:,}",
        f"- dropped: {total_prod + total_dev - kept:,} "
        "(non-main providers + rows without an image reference)",
        "",
    ]

    # --- provider inventory --------------------------------------------
    inv = con.sql(f"""
        SELECT provider_family, COUNT(*) AS n,
               MIN(reference_system_time::TIMESTAMPTZ) AS first_ts,
               MAX(reference_system_time::TIMESTAMPTZ) AS last_ts,
               SUM(inference_failure) AS failures,
               ROUND(AVG(is_accurate), 4) AS accuracy
        FROM inferences GROUP BY 1 ORDER BY n DESC, provider_family
    """).df()
    lines += ["## Provider inventory (expected: exactly four main providers)", "",
              inv.to_markdown(index=False), ""]
    unexpected = set(inv["provider_family"]) - set(db.MAIN_PROVIDERS)
    lines.append(f"- unexpected providers: {sorted(unexpected) or 'none'}")
    lines.append("")

    # --- dropped rows detail --------------------------------------------
    # db.dropped_rows() mirrors the canonical filter rules and labels each
    # excluded row with the rule(s) that removed it.
    dropped = db.dropped_rows()
    lines += ["## Dropped rows",
              "",
              "Filter rules (in `src/ai_tells_analysis/db.py`): a row is kept only if",
              "its `provider_family` is one of the four main providers **and** it references a",
              "captured frame (`captured_image_filename IS NOT NULL`). Every dropped row and its",
              "reason(s):",
              ""]
    if dropped:
        import pandas as pd
        lines += [pd.DataFrame([dict(r) for r in dropped]).to_markdown(index=False), ""]
    else:
        lines += ["- none — every raw row passed both filters", ""]

    # --- seam check -------------------------------------------------------
    seam = con.sql(f"""
        SELECT COUNT(*) AS overlap FROM sqlite_scan('{db.PROD_DB}', 'inference_results') p
        JOIN sqlite_scan('{db.DEV_DB}', 'inference_results') d
          ON p.reference_system_time = d.reference_system_time
         AND p.provider_family = d.provider_family
    """).fetchall()[0][0]
    lines += ["## Seam check (prod ends Aug 30; dev real data starts Sep 5)", "",
              f"- duplicate (timestamp, provider) pairs across the two DBs: {seam}", ""]

    # --- timestamp format variants ---------------------------------------
    # "Lacking microseconds" = the stored string has no fractional part at all
    # (the 5 rows PLAN.md §2 flags); sub-second-but-nonzero fractions are normal.
    no_us = con.sql(f"""
        SELECT source_db, provider_family, reference_system_time::VARCHAR AS ts_raw
        FROM (
            SELECT *, 'prod' AS source_db FROM sqlite_scan('{db.PROD_DB}', 'inference_results')
            UNION ALL
            SELECT *, 'dev' AS source_db FROM sqlite_scan('{db.DEV_DB}', 'inference_results')
        )
        WHERE NOT regexp_matches(reference_system_time::VARCHAR, '\\.[0-9]')
        ORDER BY ts_raw
    """).df()
    lines += ["## Timestamp format variants (rows whose stored string lacks a fractional part)", "",
              no_us.to_markdown(index=False) if len(no_us) else "- none", ""]

    # --- image-reference integrity ----------------------------------------
    n_ref = con.sql(f"SELECT COUNT(DISTINCT captured_image_filename) FROM inferences").fetchall()[0][0]
    lines += ["## Image references", "",
              f"- distinct frame filenames referenced: {n_ref:,}",
              "- (full membership check against the zip is WS1's job; PLAN.md §2 already "
              "established all prod refs exist)", ""]

    # --- canonical DB export ----------------------------------------------
    if args.write:
        dest = db.export_canonical_db(args.dest, write=True)
        n_out = sqlite3.connect(dest).execute(
            f"SELECT COUNT(*) FROM {db.CANONICAL_TABLE}").fetchone()[0]
        lines += ["## Canonical DB export", "",
                  f"- wrote {n_out:,} rows to `{dest.relative_to(db.ANALYSIS_DIR)}` "
                  "(schema + indexes from the repo's `src.database.Database`)",
                  "- later workstreams read this DB; re-integration is a one-off", ""]
    else:
        lines += ["## Canonical DB export", "",
                  f"- dry run: no DB written. Re-run with `--write` to export "
                  f"`{args.dest.relative_to(db.ANALYSIS_DIR)}`", ""]

    # --- verdict ------------------------------------------------------------
    ok = (not unexpected) and seam == 0 and kept == total_prod + total_dev - len(dropped)
    lines += ["## Verdict", "",
              f"- dataset trusted: {'YES' if ok else 'NO — see findings above'}", ""]

    out = db.REPORTS_DIR / "00_reintegration.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines))
    print(f"wrote {out}")
    print(f"kept {kept:,} rows; dropped {total_prod + total_dev - kept:,}")
    _print_drop_summary(dropped)
    if args.write:
        print(f"exported canonical DB -> {args.dest}")
    else:
        print("dry run: pass --write to export the canonical DB")
    return 0 if ok else 1


def _print_drop_summary(dropped) -> None:
    """Console summary of dropped rows and reasons (used by run_all.py too)."""
    if not dropped:
        print("dropped rows: none — every raw row passed both filters")
        return
    print(f"dropped rows ({len(dropped)}):")
    for r in dropped:
        print(f"  - [{r['source_db']} id={r['id']}] {r['provider_family']} "
              f"@ {r['reference_system_time']} guess={r['time_guess']!r}: {r['drop_reasons']}")


if __name__ == "__main__":
    raise SystemExit(main())
