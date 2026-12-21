"""EDA & data quality report (analysis/PLAN.md §3, workstream "data quality").

Sanity checks on the re-integrated dataset, kept deliberately terse: each check
states its result in one line and only expands when something is actually wrong.

All data access goes through the shared library: raw SQL lives in
``stream_analysis.loader``; the slices are pandas operations on those frames.

Run:  uv run python -m experiments.data_quality.run
      (from the analysis/ directory)
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pandas as pd  # noqa: E402

from stream_analysis import loader, metrics, paths, plotting

BACKUP_ZIP = paths.ANALYSIS_DIR / "data" / "backup" / "ai-tells-time-images.zip"

#: Expected cadence when healthy (PLAN.md §2): local every minute,
#: the three externals every 5 minutes.
EXPECTED_PER_DAY = {"local": 1440, "gemini": 288, "openai": 288, "claude": 288}


def main() -> int:
    plotting.apply_style()
    con = loader.connect()
    df = loader.rows(con)
    con.close()
    lines: list[str] = ["# Data quality report", ""]
    problems: list[str] = []

    # --- coverage vs expected cadence -------------------------------------
    pivot = loader.daily_pivot(loader.daily_counts(df), list(paths.MAIN_PROVIDERS))
    large, near_full = loader.short_days(pivot, EXPECTED_PER_DAY)

    lines += ["## Coverage", "",
              f"- {len(pivot)} days of data; {len(pivot) - len(large) - len(near_full)} "
              f"at full cadence (local 1440/day, externals 288/day), "
              f"{len(large) + len(near_full)} short.", ""]
    if len(large) + len(near_full):
        worst = loader.worst_miss(near_full, EXPECTED_PER_DAY)
        worst_txt = (f"missing at most {worst[0]} rows ({worst[1]}, {worst[2]})"
                     if worst else "no near-full days")
        lines.append(f"Short days: {len(large)} large-gap days "
                     f"({', '.join(str(d.date()) for d in large.index)}); "
                     f"{len(near_full)} near-full days, {worst_txt}.")
        lines.append("")

    # rows/day chart
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(11, 4))
    for prov in paths.MAIN_PROVIDERS:
        if prov in pivot:
            ax.plot(pivot.index, pivot[prov], label=prov, lw=0.8)
    ax.set_ylabel("rows / day")
    ax.set_title("Inference rows per day by provider")
    ax.legend()
    plotting.save_figure(fig, "data_quality/rows_per_day")

    # --- gaps ---------------------------------------------------------------
    collapsed = loader.collapse_gaps(loader.gaps(df))
    if len(collapsed):
        lines += ["## Gaps (>90 min)", ""]
        for _, r in collapsed.iterrows():
            note = " (documented stream outage)" if r["providers"] == 4 else ""
            lines.append(f"- {r['start']:%b %d} → {r['end']:%b %d}: "
                         f"{r['minutes'] / 1440:.1f} days, "
                         f"all {int(r['providers'])} providers{note}")
        lines.append("")
    else:
        lines += ["## Gaps (>90 min)", "", "- none", ""]

    # --- integrity checks (one line each; expand only on failure) ----------
    integ = loader.integrity_counts(df).iloc[0]
    dupes = loader.duplicate_keys(df)
    null_off = int(integ["null_offsets"])
    acc_mismatch = int(integ["accuracy_mismatches"])

    refs = loader.referenced_frames(df)
    with zipfile.ZipFile(BACKUP_ZIP) as zf:
        pngs = {Path(e).name for e in zf.namelist()
                if e.endswith(".png") and not e.startswith("__MACOSX")}
    membership = loader.archive_membership(refs, pngs)
    missing = membership["missing"]

    lines += ["## Integrity", "",
              f"- duplicate (timestamp, provider) rows: {len(dupes)}",
              f"- successful rows with NULL parsed_time/offset: {null_off}",
              f"- is_accurate inconsistent with |offset| ≤ 5: {acc_mismatch}",
              f"- referenced frames missing from the image archive: {len(missing):,} "
              f"(of {len(refs):,} referenced; {len(membership['unreferenced']):,} archived "
              f"frames unreferenced, e.g. recording-outage periods)", ""]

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
    # cleanup step (full scan 2026-12-21 found zero; see analysis/PLAN.md §3).
    import io
    from PIL import Image
    import numpy as np

    stats_cache = paths.ANALYSIS_DIR / "data" / "frame_stats.csv"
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

    degenerate = loader.degenerate_frames(fstats)
    invalid = loader.invalid_rows(df, fstats)

    lines += ["## Image validity screen", "",
              f"- {len(fstats):,} frames scanned; degenerate (near-uniform) frames: "
              f"{len(degenerate):,}; referenced by kept rows: {len(invalid):,}", ""]
    if len(invalid):
        problems.append(f"{len(invalid)} degenerate frames referenced by kept rows")
        lines += [degenerate.to_markdown(index=False), ""]

    # --- failures ------------------------------------------------------------
    fails = loader.failure_counts(df)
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

    out = paths.REPORTS_DIR / "data_quality.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines))
    print(f"wrote {out}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
