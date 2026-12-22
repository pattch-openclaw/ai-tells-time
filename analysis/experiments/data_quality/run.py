"""EDA & data quality report (analysis/PLAN.md §3, workstream "data quality").

Sanity checks on the re-integrated dataset, kept deliberately terse: each check
states its result in one line and only expands when something is actually wrong.

All data access goes through the shared library: raw SQL lives in
``stream_analysis.loader``; the slices are pandas operations on those frames.
Report formatting lives in ``stream_analysis.reporting``: this script
collects a :class:`DataQualityStats` snapshot and hands it to
:func:`build_report`, which renders canonical markdown deterministically.

Run:  uv run python -m experiments.data_quality.run
      (from the analysis/ directory)
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image

from stream_analysis import loader, metrics, paths, plotting, reporting

BACKUP_ZIP = paths.ANALYSIS_DIR / "data" / "backup" / "ai-tells-time-images.zip"

#: Expected cadence when healthy (PLAN.md §2): local every minute,
#: the three externals every 5 minutes.
EXPECTED_PER_DAY = {"local": 1440, "gemini": 288, "openai": 288, "claude": 288}


@dataclass
class DataQualityStats:
    """Everything the quality report needs — collected once, formatted once."""

    pivot: pd.DataFrame
    n_days: int
    n_full_cadence: int
    large_gap_days: list
    near_full_days: int
    worst_miss: tuple | None
    gaps: pd.DataFrame
    dupes: pd.DataFrame
    dup_images: pd.DataFrame
    null_offsets: int
    accuracy_mismatches: int
    n_referenced: int
    n_missing_frames: int
    n_unreferenced: int
    frames_scanned: int
    degenerate: pd.DataFrame
    n_invalid_rows: int
    failures: pd.DataFrame
    total_failures: int
    problems: list[str] = field(default_factory=list)
    verdict_ok: bool = field(init=False)

    def __post_init__(self) -> None:
        self.verdict_ok = not self.problems


def _frame_validity_stats() -> pd.DataFrame:
    """Per-frame brightness stats, cached under data/ (git-ignored).

    Degenerate frames (near-uniform brightness) would skew every model's
    reading and invalidate the row. Loose thresholds — regression guard, not
    a cleanup step (full scan 2026-12-21 found zero; see analysis/PLAN.md §3).
    Delete the cache to rescan.
    """
    stats_cache = paths.ANALYSIS_DIR / "data" / "frame_stats.csv"
    if stats_cache.exists():
        return pd.read_csv(stats_cache)

    stats_rows = []
    with zipfile.ZipFile(BACKUP_ZIP) as zf:
        for name in [e for e in zf.namelist()
                     if e.endswith(".png") and not e.startswith("__MACOSX")]:
            a = np.asarray(Image.open(io.BytesIO(zf.read(name))).convert("L"),
                           dtype=np.uint8)
            stats_rows.append((Path(name).name, float(a.mean()), float(a.std()),
                               float((a > 250).mean()), float((a < 5).mean())))
    fstats = pd.DataFrame(stats_rows,
                          columns=["frame", "mean", "std", "frac_white", "frac_black"])
    stats_cache.parent.mkdir(parents=True, exist_ok=True)
    fstats.to_csv(stats_cache, index=False)
    return fstats


def collect_stats() -> DataQualityStats:
    """Run every quality check and return the statistics snapshot."""
    con = loader.connect()
    try:
        df = loader.rows(con)
    finally:
        con.close()
    problems: list[str] = []

    # --- coverage vs expected cadence -------------------------------------
    pivot = loader.daily_pivot(loader.daily_counts(df), list(paths.MAIN_PROVIDERS))
    large, near_full = loader.short_days(pivot, EXPECTED_PER_DAY)
    worst = loader.worst_miss(near_full, EXPECTED_PER_DAY) if len(near_full) else None

    # --- gaps ---------------------------------------------------------------
    collapsed = loader.collapse_gaps(loader.gaps(df))

    # --- integrity checks ---------------------------------------------------
    integ = loader.integrity_counts(df).iloc[0]
    dupes = loader.duplicate_keys(df)
    dup_images = loader.duplicate_images(df)
    null_off = int(integ["null_offsets"])
    acc_mismatch = int(integ["accuracy_mismatches"])

    refs = loader.referenced_frames(df)
    with zipfile.ZipFile(BACKUP_ZIP) as zf:
        pngs = {Path(e).name for e in zf.namelist()
                if e.endswith(".png") and not e.startswith("__MACOSX")}
    membership = loader.archive_membership(refs, pngs)
    missing = membership["missing"]

    # --- image-side validity screen -----------------------------------------
    fstats = _frame_validity_stats()
    degenerate = loader.degenerate_frames(fstats)
    invalid = loader.invalid_rows(df, fstats)

    # --- failures ------------------------------------------------------------
    fails = loader.failure_counts(df)
    total_fail = int(fails["failures"].sum()) if len(fails) else 0

    # --- problems (verdict inputs) ---------------------------------------------
    if len(dupes):
        problems.append(f"{len(dupes)} duplicate rows")
    if len(dup_images):
        problems.append(f"{len(dup_images)} repeat (provider, image) inferences")
    if null_off:
        problems.append(f"{null_off} successful rows with NULL offset")
    if acc_mismatch:
        problems.append(f"{acc_mismatch} is_accurate mismatches")
    if missing:
        problems.append(f"{len(missing)} referenced frames missing from archive")
    if len(invalid):
        problems.append(f"{len(invalid)} degenerate frames referenced by kept rows")

    return DataQualityStats(
        pivot=pivot,
        n_days=len(pivot),
        n_full_cadence=len(pivot) - len(large) - len(near_full),
        large_gap_days=list(large.index),
        near_full_days=len(near_full),
        worst_miss=worst,
        gaps=collapsed,
        dupes=dupes,
        dup_images=dup_images,
        null_offsets=null_off,
        accuracy_mismatches=acc_mismatch,
        n_referenced=len(refs),
        n_missing_frames=len(missing),
        n_unreferenced=len(membership["unreferenced"]),
        frames_scanned=len(fstats),
        degenerate=degenerate,
        n_invalid_rows=len(invalid),
        failures=fails,
        total_failures=total_fail,
        problems=problems,
    )


def _rows_per_day_chart(stats_pivot: pd.DataFrame) -> None:
    """Rows/day by provider chart -> reports/data_quality/rows_per_day.png."""
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(11, 4))
    for prov in paths.MAIN_PROVIDERS:
        if prov in stats_pivot:
            ax.plot(stats_pivot.index, stats_pivot[prov], label=prov, lw=0.8)
    ax.set_ylabel("rows / day")
    ax.set_title("Inference rows per day by provider")
    ax.legend()
    plotting.save_figure(fig, "data_quality/rows_per_day")


def build_report(stats: DataQualityStats) -> reporting.Report:
    """Deterministically format the quality statistics as markdown."""
    report = reporting.Report("Data quality report")

    report.heading("Coverage")
    report.stats({
        "days of data": stats.n_days,
        "days at full cadence (local 1440/day, externals 288/day)": stats.n_full_cadence,
        "large-gap days": len(stats.large_gap_days),
        "near-full days": stats.near_full_days,
    })
    if len(stats.large_gap_days) + stats.near_full_days:
        worst_txt = (f"missing at most {stats.worst_miss[0]} rows "
                     f"({stats.worst_miss[1]}, {stats.worst_miss[2]})"
                     if stats.worst_miss else "no near-full days")
        report.paragraph(
            f"Short days: {len(stats.large_gap_days)} large-gap days "
            f"({', '.join(str(d.date()) for d in stats.large_gap_days)}); "
            f"{stats.near_full_days} near-full days, {worst_txt}."
        )
    report.figure("data_quality/rows_per_day.png", "Inference rows per day by provider")


    report.heading("Gaps (>90 min)")
    if len(stats.gaps):
        items = []
        for _, r in stats.gaps.iterrows():
            note = " (documented stream outage)" if r["providers"] == 4 else ""
            items.append(f"{r['start']:%b %d} → {r['end']:%b %d}: "
                         f"{r['minutes'] / 1440:.1f} days, "
                         f"all {int(r['providers'])} providers{note}")
        report.bullets(items)
    else:
        report.bullets(["none"])

    report.heading("Integrity")
    report.stats({
        "duplicate (timestamp, provider) rows": len(stats.dupes),
        "repeat (provider, image) inferences": len(stats.dup_images),
        "successful rows with NULL parsed_time/offset": stats.null_offsets,
        "is_accurate inconsistent with |offset| ≤ 5": stats.accuracy_mismatches,
        "referenced frames missing from the image archive": stats.n_missing_frames,
        "frames referenced": stats.n_referenced,
        "archived frames unreferenced (e.g. recording-outage periods)": stats.n_unreferenced,
    })
    if len(stats.dupes):
        report.paragraph("Duplicate rows:")
        report.table(stats.dupes)
    if len(stats.dup_images):
        report.paragraph("Repeat (provider, image) inferences:")
        report.table(stats.dup_images)

    report.heading("Image validity screen")
    report.stats({
        "frames scanned": stats.frames_scanned,
        "degenerate (near-uniform) frames": len(stats.degenerate),
        "referenced by kept rows": stats.n_invalid_rows,
    })
    if len(stats.degenerate):
        report.table(stats.degenerate)

    report.heading("Failures")
    fail_breakdown = ", ".join(f"{r.provider_family} {int(r.failures)}"
                               for r in stats.failures.itertuples())
    report.stats({"failed inferences": stats.total_failures,
                  "by provider": fail_breakdown or "none"})

    report.heading("Verdict")
    report.bullets([
        f"dataset clean for downstream work: {'YES' if stats.verdict_ok else 'NO'}"
    ])
    if not stats.verdict_ok:
        report.paragraph("Problems found:")
        report.bullets(stats.problems)
    return report


def main() -> int:
    plotting.apply_style()
    stats = collect_stats()
    _rows_per_day_chart(stats.pivot)
    out = build_report(stats).write(paths.REPORTS_DIR / "data_quality.md")

    print(f"wrote {out}")
    return 0 if stats.verdict_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())