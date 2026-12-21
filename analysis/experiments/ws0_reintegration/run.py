"""WS0 — Data re-integration (PLAN.md §3).

Unions prod_inference.db + dev_inference.db into the canonical dataset, runs
the manual-inspection checklist, and writes analysis/reports/00_reintegration.md.

All data access goes through the shared library: raw SQL lives in
``ai_tells_analysis.loader``, pandas slicing in ``ai_tells_analysis.data``.

Run:  analysis/.venv/bin/python -m experiments.ws0_reintegration.run
      (from the analysis/ directory)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai_tells_analysis import db, loader  # noqa: E402


def main() -> int:
    con = loader.connect()
    lines: list[str] = ["# WS0 — Re-integration inspection log", ""]

    # --- row accounting -------------------------------------------------
    raw = loader.raw_counts(con)
    total_raw = int(raw["n"].sum())
    kept = len(loader.rows(con))

    lines += [
        "## Row accounting",
        "",
        f"- prod rows: {int(raw.loc[raw['source_db'] == 'prod', 'n'].iloc[0]):,}",
        f"- dev rows: {int(raw.loc[raw['source_db'] == 'dev', 'n'].iloc[0]):,}",
        f"- canonical (kept): {kept:,}",
        f"- dropped: {total_raw - kept:,} "
        "(non-main providers + rows without an image reference)",
        "",
    ]

    # --- provider inventory --------------------------------------------
    inv = loader.provider_counts(con)
    lines += ["## Provider inventory (expected: exactly four main providers)", "",
              inv.to_markdown(index=False), ""]
    unexpected = set(inv["provider_family"]) - set(db.MAIN_PROVIDERS)
    lines.append(f"- unexpected providers: {sorted(unexpected) or 'none'}")
    lines.append("")

    # --- dropped rows detail --------------------------------------------
    dropped = loader.dropped_rows(con)
    lines += ["## Dropped rows",
              "",
              "Filter rules (mirrored from `src/ai_tells_analysis/db.py`): a row is kept only if",
              "its `provider_family` is one of the four main providers **and** it references a",
              "captured frame (`captured_image_filename IS NOT NULL`). Every dropped row and its",
              "reason(s):",
              ""]
    if len(dropped):
        lines += [dropped.to_markdown(index=False), ""]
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
    n_ref = con.sql(f"SELECT COUNT(DISTINCT captured_image_filename) FROM {db.CANONICAL_TABLE}").fetchall()[0][0]
    lines += ["## Image references", "",
              f"- distinct frame filenames referenced: {n_ref:,}",
              "- (full membership check against the zip is WS1's job; PLAN.md §2 already "
              "established all prod refs exist)", ""]

    # --- verdict ------------------------------------------------------------
    ok = (not unexpected) and seam == 0 and kept == total_raw - len(dropped)
    lines += ["## Verdict", "",
              f"- dataset trusted: {'YES' if ok else 'NO — see findings above'}", ""]

    out = db.REPORTS_DIR / "00_reintegration.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines))
    print(f"wrote {out}")
    print(f"kept {kept:,} rows; dropped {total_raw - kept:,}")
    _print_drop_summary(dropped)
    return 0 if ok else 1


def _print_drop_summary(dropped) -> None:
    """Console summary of dropped rows and reasons (used by run_all.py too)."""
    if dropped.empty:
        print("dropped rows: none — every raw row passed both filters")
        return
    print(f"dropped rows ({len(dropped)}):")
    for _, r in dropped.iterrows():
        print(f"  - [{r['source_db']} id={r['id']}] {r['provider_family']} "
              f"@ {r['reference_system_time']} guess={r['time_guess']!r}: {r['drop_reasons']}")


if __name__ == "__main__":
    raise SystemExit(main())
