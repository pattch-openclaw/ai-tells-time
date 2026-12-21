"""WS1 — EDA & data quality report (PLAN.md §3).

Sanity checks on the re-integrated dataset, kept deliberately terse: each check
states its result in one line and only expands when something is actually wrong.
Writes analysis/reports/01_data_quality.md plus charts under analysis/reports/ws1/.

Run:  analysis/.venv/bin/python -m experiments.ws1_data_quality.run
      (from the analysis/ directory)
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pandas as pd  # noqa: E402

from ai_tells_analysis import db, plotting  # noqa: E402

BACKUP_ZIP = db.ANALYSIS_DIR / "data" / "backup" / "ai-tells-time-images.zip"

#: Expected cadence when healthy (PLAN.md §2): local every minute,
#: the three externals every 5 minutes.
EXPECTED_PER_DAY = {"local": 1440, "gemini": 288, "openai": 288, "claude": 288}


def main() -> int:
    plotting.apply_style()
    con = db.connect()
    lines: list[str] = ["# WS1 — Data quality report", ""]
    problems: list[str] = []

    # --- coverage vs expected cadence -------------------------------------
    daily = con.sql(f"""
        SELECT CAST(reference_time AS DATE) AS day, provider_family, COUNT(*) AS n
        FROM {db.CANONICAL_TABLE} GROUP BY 1, 2 ORDER BY 1, 2
    """).df()
    pivot = daily.pivot(index="day", columns="provider_family", values="n").fillna(0).astype(int)
    expected = pd.Series(EXPECTED_PER_DAY).reindex(pivot.columns)
    short = pivot[(pivot.lt(expected, axis=1)).any(axis=1)]

    lines += ["## Coverage", "",
              f"- {len(pivot)} days of data; {len(pivot) - len(short)} at full cadence "
              f"(local 1440/day, externals 288/day), {len(short)} short.", ""]
    if len(short):
        # Only expand when there is something to explain: split the short days
        # into big outages vs near-full days missing a handful of rows.
        # A day is "large-gap" if any provider fell below 70% of its expectation;
        # otherwise it is near-full (a handful of missed minutes). Report the
        # worst near-full day's shortfall in absolute rows (max across providers).
        ratio = short.div(expected.reindex(short.columns), axis=1)
        partial = short[ratio.min(axis=1).gt(0.7)]
        outage = short.drop(partial.index, errors="ignore")
        if len(partial):
            # Per-provider shortfall vs its own expectation; report the largest
            # single miss as "N rows (provider, on DATE)".
            gap = (expected.reindex(partial.columns) - partial)
            worst_val, (worst_day, worst_prov) = gap.max().max(), gap.stack().idxmax()
            shortfall = f"{int(worst_val)} rows ({worst_prov}, {worst_day:%b %d})"
        else:
            shortfall = "0 rows"
        lines.append(f"Short days: {len(outage)} large-gap days "
                     f"({', '.join(str(d.date()) for d in outage.index)}); "
                     f"{len(partial)} near-full days missing at most {shortfall}.")
        lines.append("")

    # rows/day chart
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(11, 4))
    for prov in db.MAIN_PROVIDERS:
        if prov in pivot:
            ax.plot(pivot.index, pivot[prov], label=prov, lw=0.8)
    ax.set_ylabel("rows / day")
    ax.set_title("Inference rows per day by provider")
    ax.legend()
    plotting.save_figure(fig, "ws1/rows_per_day")

    # --- gaps ---------------------------------------------------------------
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

    if len(gaps):
        # Collapse per-provider duplicates of the same outage into one line.
        span = gaps.groupby(gaps["gap_start"].dt.date).agg(
            start=("gap_start", "min"), end=("gap_end", "max"),
            minutes=("gap_minutes", "max"), providers=("provider_family", "nunique"))
        lines += ["## Gaps (>90 min)", ""]
        for _, r in span.iterrows():
            lines.append(f"- {r['start']:%b %d} → {r['end']:%b %d}: "
                         f"{r['minutes'] / 1440:.1f} days, all {int(r['providers'])} providers "
                         "(documented stream outage)" if r["providers"] == 4 else
                         f"- {r['start']:%b %d} → {r['end']:%b %d}: "
                         f"{r['minutes'] / 1440:.1f} days, {int(r['providers'])} providers")
        lines.append("")
    else:
        lines += ["## Gaps (>90 min)", "", "- none", ""]

    # --- integrity checks (one line each; expand only on failure) ----------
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

    refs = {r[0] for r in con.sql(f"""
        SELECT DISTINCT captured_image_filename FROM {db.CANONICAL_TABLE}
    """).fetchall()}
    with zipfile.ZipFile(BACKUP_ZIP) as zf:
        pngs = {Path(e).name for e in zf.namelist()
                if e.endswith(".png") and not e.startswith("__MACOSX")}
    missing = refs - pngs

    lines += ["## Integrity", "",
              f"- duplicate (timestamp, provider) rows: {len(dupes)}",
              f"- successful rows with NULL parsed_time/offset: {null_off}",
              f"- is_accurate inconsistent with |offset| ≤ 5: {acc_mismatch}",
              f"- referenced frames missing from the image archive: {len(missing):,} "
              f"(of {len(refs):,} referenced; {len(pngs) - len(refs & pngs):,} archived frames "
              f"unreferenced, e.g. recording-outage periods)", ""]

    if len(dupes):
        problems.append(f"{len(dupes)} duplicate rows")
        lines += [dupes.to_markdown(index=False), ""]
    if null_off:
        problems.append(f"{null_off} successful rows with NULL offset")
    if acc_mismatch:
        problems.append(f"{acc_mismatch} is_accurate mismatches")
    if missing:
        problems.append(f"{len(missing)} referenced frames missing from archive")

    # --- image-side validity screen -----------------------------------------
    # Degenerate frames (near-uniform brightness) would skew every model's
    # reading and invalidate the row. Stats cached under data/ (git-ignored);
    # delete the cache to rescan. Loose thresholds — regression guard, not a
    # cleanup step (full scan 2026-12-21 found zero; see PLAN.md §3 WS1).
    import io
    from PIL import Image
    import numpy as np

    DEGENERATE = {"std_lt": 10.0, "frac_extreme_gt": 0.9, "mean_lt": 20.0, "mean_gt": 235.0}
    stats_cache = db.ANALYSIS_DIR / "data" / "frame_stats.csv"
    if stats_cache.exists():
        fstats = pd.read_csv(stats_cache)
    else:
        stats_rows = []
        with zipfile.ZipFile(BACKUP_ZIP) as zf:
            for name in [e for e in zf.namelist()
                         if e.endswith(".png") and not e.startswith("__MACOSX")]:
                a = np.asarray(Image.open(io.BytesIO(zf.read(name))).convert("L"), dtype=np.uint8)
                stats_rows.append((Path(name).name, float(a.mean()), float(a.std()),
                                   float((a > 250).mean()), float((a < 5).mean())))
        fstats = pd.DataFrame(stats_rows, columns=["frame", "mean", "std", "frac_white", "frac_black"])
        stats_cache.parent.mkdir(parents=True, exist_ok=True)
        fstats.to_csv(stats_cache, index=False)

    degenerate = fstats[
        (fstats["std"] < DEGENERATE["std_lt"])
        | (fstats["frac_white"] > DEGENERATE["frac_extreme_gt"])
        | (fstats["frac_black"] > DEGENERATE["frac_extreme_gt"])
        | (fstats["mean"] < DEGENERATE["mean_lt"])
        | (fstats["mean"] > DEGENERATE["mean_gt"])
    ]
    deg_refs = int(degenerate["frame"].isin(refs).sum()) if len(degenerate) else 0

    lines += ["## Image validity screen", "",
              f"- {len(fstats):,} frames scanned; degenerate (near-uniform) frames: "
              f"{len(degenerate):,}; referenced by kept rows: {deg_refs:,}", ""]
    if deg_refs:
        problems.append(f"{deg_refs} degenerate frames referenced by kept rows")
        lines += [degenerate.to_markdown(index=False), ""]

    # --- failures ------------------------------------------------------------
    fails = con.sql(f"""
        SELECT provider_family, COUNT(*) AS failures
        FROM {db.CANONICAL_TABLE} WHERE inference_failure = 1 GROUP BY 1 ORDER BY failures DESC
    """).df()
    total_fail = int(fails["failures"].sum()) if len(fails) else 0
    lines += ["## Failures", "",
              f"- {total_fail} failed inferences: "
              + ", ".join(f"{r.provider_family} {int(r.failures)}" for r in fails.itertuples()),
              ""]

    # --- verdict ---------------------------------------------------------------
    ok = not problems
    lines += ["## Verdict", "",
              f"- dataset clean for downstream work: {'YES' if ok else 'NO'}", ""]
    if not ok:
        lines += ["Problems found:", ""] + [f"- {p}" for p in problems] + [""]

    out = db.REPORTS_DIR / "01_data_quality.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines))
    print(f"wrote {out}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
