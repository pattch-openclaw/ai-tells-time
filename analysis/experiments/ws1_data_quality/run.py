"""WS1 — EDA & data quality report (PLAN.md §3).

Coverage vs expected cadence, sub-hour gaps, anomalies (duplicates, NULL
offsets, image-reference integrity against the zip), and the headline data
facts every later workstream leans on. Writes analysis/reports/01_data_quality.md
plus charts under analysis/reports/ws1/.

Run:  analysis/.venv/bin/python -m experiments.ws1_data_quality.run
      (from the analysis/ directory)
"""

from __future__ import annotations

import sqlite3
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pandas as pd  # noqa: E402

from ai_tells_analysis import db, plotting  # noqa: E402

BACKUP_ZIP = db.ANALYSIS_DIR / "data" / "backup" / "ai-tells-time-images.zip"

#: Expected cadence when healthy (PLAN.md §2): local every minute,
#: the three externals every 5 minutes → ~2,304 rows/day.
EXPECTED_PER_DAY = {"local": 1440, "gemini": 288, "openai": 288, "claude": 288}


def main() -> int:
    plotting.apply_style()
    con = db.connect()
    lines: list[str] = ["# WS1 — Data quality report", ""]

    # --- coverage: rows per day vs expected cadence ----------------------
    daily = con.sql(f"""
        SELECT CAST(reference_time AS DATE) AS day, provider_family, COUNT(*) AS n
        FROM {db.CANONICAL_TABLE} GROUP BY 1, 2 ORDER BY 1, 2
    """).df()
    pivot = daily.pivot(index="day", columns="provider_family", values="n").fillna(0).astype(int)
    expected = pd.Series(EXPECTED_PER_DAY).reindex(pivot.columns)
    short = pivot[(pivot.lt(expected, axis=1)).any(axis=1)]
    lines += ["## Coverage vs expected cadence", "",
              f"- days with data: {len(pivot)} (expected span Aug 7 → Oct 26 minus outages)",
              f"- days below full cadence for any provider: {len(short)}", ""]
    if len(short):
        lines += ["Days below expected cadence (local=1440, externals=288/day):", "",
                  short.to_markdown(), ""]

    # rows/day histogram chart
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(11, 4))
    for prov in db.MAIN_PROVIDERS:
        if prov in pivot:
            ax.plot(pivot.index, pivot[prov], label=prov, lw=0.8)
    ax.set_ylabel("rows / day")
    ax.set_title("Inference rows per day by provider")
    ax.legend()
    plotting.save_figure(fig, "ws1/rows_per_day")

    # --- sub-hour gaps ----------------------------------------------------
    gaps = con.sql(f"""
        WITH ordered AS (
            SELECT provider_family, reference_time,
                   LAG(reference_time) OVER (PARTITION BY provider_family ORDER BY reference_time) AS prev
            FROM {db.CANONICAL_TABLE}
        )
        SELECT provider_family, prev AS gap_start, reference_time AS gap_end,
               epoch(reference_time - prev) / 60.0 AS gap_minutes
        FROM ordered
        WHERE prev IS NOT NULL AND epoch(reference_time - prev) > 90 * 60
        ORDER BY gap_minutes DESC, provider_family, gap_start
    """).df()
    lines += ["## Sub-hour+ gaps (>90 min between consecutive rows of a provider)", "",
              gaps.to_markdown(index=False) if len(gaps) else "- none", ""]

    # --- anomalies ----------------------------------------------------------
    dupes = con.sql(f"""
        SELECT reference_time, provider_family, COUNT(*) AS n
        FROM {db.CANONICAL_TABLE} GROUP BY 1, 2 HAVING n > 1
    """).df()
    null_off = con.sql(f"""
        SELECT COUNT(*) AS n FROM {db.CANONICAL_TABLE}
        WHERE inference_failure = 0 AND (parsed_time IS NULL OR guessed_offset_minutes IS NULL)
    """).fetchall()[0][0]
    acc_mismatch = con.sql(f"""
        SELECT COUNT(*) AS n FROM {db.CANONICAL_TABLE}
        WHERE is_accurate <> (ABS(guessed_offset_minutes) <= 5)
    """).fetchall()[0][0]

    lines += ["## Anomalies", "",
              f"- duplicate (timestamp, provider) rows: {len(dupes)}",
              f"- successful rows with NULL parsed_time/offset: {null_off}",
              f"- rows where is_accurate disagrees with |guessed_offset_minutes| ≤ 5: {acc_mismatch}",
              ""]

    # --- image-reference integrity against the zip ---------------------------
    refs = {r[0] for r in con.sql(f"""
        SELECT DISTINCT captured_image_filename FROM {db.CANONICAL_TABLE}
    """).fetchall()}
    with zipfile.ZipFile(BACKUP_ZIP) as zf:
        pngs = {Path(e).name for e in zf.namelist()
                if e.endswith(".png") and not e.startswith("__MACOSX")}
    missing = refs - pngs
    unreferenced = pngs - refs
    lines += ["## Image-reference integrity (vs data/backup/ai-tells-time-images.zip)", "",
              f"- distinct frames referenced by the dataset: {len(refs):,}",
              f"- PNGs in the archive: {len(pngs):,}",
              f"- referenced but missing from archive: {len(missing):,}",
              f"- archived but never referenced (e.g. recording-outage periods): {len(unreferenced):,}",
              ""]

    # --- failure inventory ---------------------------------------------------
    fails = con.sql(f"""
        SELECT provider_family, COUNT(*) AS failures,
               ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 3) AS pct_of_provider
        FROM {db.CANONICAL_TABLE} WHERE inference_failure = 1 GROUP BY 1 ORDER BY failures DESC, provider_family
    """).df()
    lines += ["## Failure inventory", "", fails.to_markdown(index=False), ""]

    # --- verdict ---------------------------------------------------------------
    ok = len(dupes) == 0 and null_off == 0 and acc_mismatch == 0 and len(missing) == 0
    lines += ["## Verdict", "",
              f"- dataset clean for downstream work: {'YES' if ok else 'NO — investigate above'}", ""]

    out = db.REPORTS_DIR / "01_data_quality.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines))
    print(f"wrote {out}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
