"""Data re-integration (analysis/PLAN.md §3, workstream "re-integration").

The real deliverable is a **clean canonical DB** that every later
workstream reads, so no experiment ever re-integrates: this script unions
prod_inference.db + dev_inference.db, runs the manual-inspection checklist,
writes analysis/reports/reintegration.md, and (with --write) exports the
re-integrated dataset to analysis/data/ingest/canonical_inference.db via the
repo's existing src.database.Database abstraction.

Without --write this is a dry run: the report is generated exactly as usual,
but nothing is written to the canonical DB location.

Report generation follows the shared pattern: data collection produces a
:class:`ReintegrationStats` snapshot (statistics, not log lines), and
:func:`build_report` deterministically formats it into markdown via
``stream_analysis.reporting``.

This script contains no SQL. The source DBs are read as DataFrames by
:func:`stream_analysis.loader.source_rows`, and every check below is a pandas
operation in :mod:`stream_analysis.loader` — including the canonical filter
rules, which live in one place (:func:`stream_analysis.loader.in_canonical_scope`)
shared with the export.

Run:  uv run python -m experiments.reintegration.run [--write]
      (from the analysis/ directory)
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from stream_analysis import db_writer, loader, paths, reporting


@dataclass
class ReintegrationStats:
    """Everything the inspection report needs — collected once, formatted once."""

    total_prod: int
    total_dev: int
    kept: int
    provider_inventory: pd.DataFrame
    unexpected_providers: list[str]
    dropped_rows: pd.DataFrame
    seam_overlap: int
    no_microseconds: pd.DataFrame
    n_image_refs: int
    exported: bool = False
    export_dest: Path | None = None
    export_rows: int = 0
    verdict_ok: bool = field(init=False)

    def __post_init__(self) -> None:
        self.verdict_ok = (
            not self.unexpected_providers
            and self.seam_overlap == 0
            and self.kept == self.total_prod + self.total_dev - len(self.dropped_rows)
        )

    @property
    def dropped(self) -> int:
        return self.total_prod + self.total_dev - self.kept


def collect_stats(*, write: bool, dest: Path) -> ReintegrationStats:
    """Run every inspection check and return the statistics snapshot.

    Reads the two *source* DBs as DataFrames — this experiment characterizes what
    the export would produce, so it must run before the canonical DB exists.
    The canonical filter rules come from :func:`stream_analysis.loader.in_canonical_scope`,
    the same pandas predicate the export's scope is described by, not re-implemented.
    """
    # --- read the sources as DataFrames ------------------------------------
    prod = loader.source_rows("prod")
    dev = loader.source_rows("dev")
    # The timestamp-format check inspects the stored *text*, so it reads a copy
    # with timestamps left unparsed.
    raw = pd.concat(
        [loader.source_rows(s, parse_timestamps=False).assign(source_db=s)
         for s in ("prod", "dev")],
        ignore_index=True,
    )
    both = pd.concat([prod.assign(source_db="prod"), dev.assign(source_db="dev")],
                     ignore_index=True)

    # --- row accounting -----------------------------------------------------
    total_prod, total_dev = len(prod), len(dev)

    # --- canonical scope applied to the sources -----------------------------
    kept_df = loader.canonical(both)
    inventory = loader.provider_inventory(kept_df)
    unexpected = sorted(set(inventory["provider_family"]) - set(paths.MAIN_PROVIDERS))

    # --- seam check ---------------------------------------------------------
    seam_overlap = loader.seam_overlap(prod, dev)

    # --- timestamp format variants ------------------------------------------
    # "Lacking microseconds" = the stored string has no fractional part at all
    # (the 5 rows PLAN.md §2 flags); sub-second-nonzero fractions are normal.
    no_us = loader.timestamps_without_microseconds(raw)

    # --- image-reference integrity -------------------------------------------
    n_image_refs = loader.distinct_image_refs(kept_df)

    # kept rows: the count the export itself would produce, via its own path
    kept = db_writer.canonical_row_count()

    # --- dropped rows detail -------------------------------------------------
    # Same scope predicate, applied to explain every exclusion.
    dropped_frame = both[~loader.in_canonical_scope(both)].copy()
    dropped_frame["drop_reasons"] = loader.drop_reasons(dropped_frame)
    dropped_frame = dropped_frame[
        ["source_db", "id", "provider_family", "reference_system_time",
         "time_guess", "captured_image_filename", "drop_reasons"]].copy()
    # The report shows these as stored text: the timestamp keeps its ISO-8601
    # form, and an absent image reference renders blank rather than as NaN.
    dropped_frame["reference_system_time"] = (
        dropped_frame["reference_system_time"].dt.strftime("%Y-%m-%dT%H:%M:%S") + "+00:00")
    dropped_frame["captured_image_filename"] = (
        dropped_frame["captured_image_filename"].fillna(""))

    # --- canonical DB export ----------------------------------------------
    # The export writes the artifact; counting it back is a read of that
    # artifact through the loader, not a query written here.
    exported, export_dest, export_rows = False, None, 0
    if write:
        export_dest = db_writer.export_canonical_db(dest, write=True)
        con = loader.connect(export_dest)
        try:
            export_rows = len(loader.rows(con))
        finally:
            con.close()
        exported = True

    return ReintegrationStats(
        total_prod=total_prod,
        total_dev=total_dev,
        kept=kept,
        provider_inventory=inventory,
        unexpected_providers=unexpected,
        dropped_rows=dropped_frame,
        seam_overlap=seam_overlap,
        no_microseconds=no_us,
        n_image_refs=n_image_refs,
        exported=exported,
        export_dest=export_dest,
        export_rows=export_rows,
    )


def _display_path(path: Path) -> str:
    """Path relative to analysis/ when inside it, absolute otherwise."""
    try:
        return str(path.relative_to(paths.ANALYSIS_DIR))
    except ValueError:
        return str(path)


def build_report(stats: ReintegrationStats) -> reporting.Report:
    """Deterministically format the inspection statistics as markdown."""
    report = reporting.Report("Data re-integration — inspection log")

    report.heading("Row accounting")
    report.stats({
        "prod rows": stats.total_prod,
        "dev rows": stats.total_dev,
        "canonical (kept)": stats.kept,
        "dropped (non-main providers + rows without an image reference)": stats.dropped,
    })

    report.heading("Provider inventory (expected: exactly four main providers)")
    report.table(stats.provider_inventory)
    report.bullets([f"unexpected providers: {stats.unexpected_providers or 'none'}"])

    report.heading("Dropped rows")
    report.paragraph(
        "Filter rules (in `lib/stream_analysis/db.py`): a row is kept only if "
        "its `provider_family` is one of the four main providers **and** it references a "
        "captured frame (`captured_image_filename IS NOT NULL`). Every dropped row "
        "and its reason(s):"
    )
    report.table(stats.dropped_rows)

    report.heading("Seam check (prod ends Aug 30; dev real data starts Sep 5)")
    report.stats({
        "duplicate (timestamp, provider) pairs across the two DBs": stats.seam_overlap,
    })

    report.heading("Timestamp format variants (rows whose stored string lacks a fractional part)")
    report.table(stats.no_microseconds)

    report.heading("Image references")
    report.stats({"distinct frame filenames referenced": stats.n_image_refs})
    report.paragraph(
        "(Full membership check against the zip belongs to the data-quality "
        "workstream; PLAN.md §2 already established all prod refs exist.)"
    )

    report.heading("Canonical DB export")
    if stats.exported and stats.export_dest is not None:
        report.bullets([
            f"wrote {stats.export_rows:,} rows to "
            f"`{_display_path(stats.export_dest)}` "
            "(schema + indexes from the repo's `src.database.Database`)",
            "later workstreams read this DB; re-integration is a one-off",
        ])
    else:
        report.paragraph(
            "Dry run: no DB written. Re-run with `--write` to export "
            f"`{_display_path(paths.CANONICAL_DB)}`"
        )

    report.heading("Verdict")
    report.bullets([
        f"dataset trusted: {'YES' if stats.verdict_ok else 'NO — see findings above'}"
    ])
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true",
                        help="export the canonical DB (default: dry run, report only)")
    parser.add_argument("--dest", type=Path, default=paths.CANONICAL_DB,
                        help=f"canonical DB destination (default: {paths.CANONICAL_DB})")
    args = parser.parse_args(argv)

    stats = collect_stats(write=args.write, dest=args.dest)
    out = build_report(stats).write(paths.REPORTS_DIR / "reintegration.md")

    print(f"wrote {out}")
    print(f"kept {stats.kept:,} rows; dropped {stats.dropped:,}")
    _print_drop_summary(stats.dropped_rows)
    if stats.exported:
        print(f"exported canonical DB -> {stats.export_dest}")
    else:
        print("dry run: pass --write to export the canonical DB")
    return 0 if stats.verdict_ok else 1


def _print_drop_summary(dropped: pd.DataFrame) -> None:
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