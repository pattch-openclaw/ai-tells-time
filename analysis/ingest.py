#!/usr/bin/env python3
"""
Ingest the Google Drive backup into the analysis working area.

Copies *.db files from data/backup/ into data/ingest/ (leaving the backup
untouched), validates the SQLite schema, prints a data-quality summary, and
optionally unzips the captured-images archive.

Usage:
    analysis/.venv/bin/python analysis/ingest.py [--images]

Stdlib only, so it runs before the analysis deps are installed.
"""

import argparse
import json
import shutil
import sqlite3
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ANALYSIS_DIR = Path(__file__).parent
BACKUP_DIR = ANALYSIS_DIR / "data" / "backup"
INGEST_DIR = ANALYSIS_DIR / "data" / "ingest"
IMAGES_DIR = ANALYSIS_DIR / "data" / "images"

# Analysis scope (revised 2026-12-15): prod_inference.db AND dev_inference.db,
# re-integrated via WS0 (see PLAN.md). After the Aug 30 outage the script was
# restarted writing to the dev DB in error, so dev holds Sep 5 - Oct 26 real
# stream data (~117k rows) plus one stray test row. Only the four main providers
# (local/gemini/openai/claude) are integrated; test providers are excluded.
# Known gaps are real (script crashes, not missing backup data): ~35 h recording
# outage Aug 6-7 2026 and full stream outage Aug 30 - Sep 5 2026.
SCOPE_NOTE = (
    "Analysis scope (revised 2026-12-15): prod_inference.db + dev_inference.db, "
    "re-integrated via WS0 into one dataset restricted to the four main providers "
    "(local/gemini/openai/claude); no test providers. After the Aug 30 outage the "
    "script was restarted writing to the dev DB in error, so dev holds Sep 5 - "
    "Oct 26 real stream data. Known gaps are real: ~35 h recording outage Aug 6-7 "
    "2026 and full stream outage Aug 30 - Sep 5 2026."
)

EXPECTED_TABLE = "inference_results"
EXPECTED_COLUMNS = {
    "id", "reference_system_time", "model_name", "provider_family",
    "time_guess", "inference_failure", "captured_image_filename",
    "parsed_time", "guessed_offset_minutes", "is_accurate",
    "webcam_model", "clock_model", "created_at",
}


def summarize_db(path: Path) -> dict:
    """Open a copied DB read-only and produce a quality summary."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    summary: dict = {"path": str(path), "size_bytes": path.stat().st_size}

    tables = [r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    summary["tables"] = tables

    if EXPECTED_TABLE not in tables:
        summary["schema_ok"] = False
        conn.close()
        return summary

    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({EXPECTED_TABLE})")}
    summary["schema_ok"] = cols >= EXPECTED_COLUMNS
    summary["missing_columns"] = sorted(EXPECTED_COLUMNS - cols)

    row = conn.execute(
        f"SELECT COUNT(*) AS n, "
        f"MIN(reference_system_time) AS first_ts, "
        f"MAX(reference_system_time) AS last_ts "
        f"FROM {EXPECTED_TABLE}"
    ).fetchone()
    summary["row_count"] = row["n"]
    summary["first_ts"] = row["first_ts"]
    summary["last_ts"] = row["last_ts"]

    summary["by_provider_family"] = [
        dict(r) for r in conn.execute(
            f"SELECT provider_family, COUNT(*) AS n, "
            f"SUM(inference_failure) AS failures, "
            f"AVG(is_accurate) AS accuracy "
            f"FROM {EXPECTED_TABLE} GROUP BY provider_family ORDER BY n DESC")
    ]
    summary["by_model_name"] = [
        dict(r) for r in conn.execute(
            f"SELECT model_name, provider_family, COUNT(*) AS n, "
            f"SUM(inference_failure) AS failures, "
            f"AVG(is_accurate) AS accuracy "
            f"FROM {EXPECTED_TABLE} GROUP BY model_name, provider_family "
            f"ORDER BY n DESC LIMIT 40")
    ]
    summary["null_guessed_offset"] = conn.execute(
        f"SELECT COUNT(*) AS n FROM {EXPECTED_TABLE} "
        f"WHERE guessed_offset_minutes IS NULL AND inference_failure = 0"
    ).fetchone()["n"]
    summary["with_image_ref"] = conn.execute(
        f"SELECT COUNT(*) AS n FROM {EXPECTED_TABLE} "
        f"WHERE captured_image_filename IS NOT NULL"
    ).fetchone()["n"]

    conn.close()
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--images", action="store_true",
                        help="also unzip any image archive found in the backup")
    args = parser.parse_args()

    if not BACKUP_DIR.is_dir():
        print(f"No backup directory at {BACKUP_DIR}", file=sys.stderr)
        return 1

    dbs = sorted(BACKUP_DIR.glob("*.db"))
    if not dbs:
        print(f"No *.db files found in {BACKUP_DIR}", file=sys.stderr)
        return 1

    INGEST_DIR.mkdir(parents=True, exist_ok=True)

    manifest = {"ingested_at": datetime.now(timezone.utc).isoformat(),
                "scope_note": SCOPE_NOTE,
                "analysis_targets": ["prod_inference.db", "dev_inference.db"],
                "databases": [], "images": None}

    for db_path in dbs:
        dest = INGEST_DIR / db_path.name
        shutil.copy2(db_path, dest)  # backup stays untouched
        summary = summarize_db(dest)
        manifest["databases"].append(summary)
        status = "OK" if summary.get("schema_ok") else "SCHEMA MISMATCH"
        print(f"\n=== {db_path.name} [{status}] ===")
        print(f"  rows: {summary.get('row_count', 0):,}  "
              f"span: {summary.get('first_ts')} -> {summary.get('last_ts')}")
        print(f"  provider families: "
              f"{[(r['provider_family'], r['n']) for r in summary.get('by_provider_family', [])]}")
        print(f"  models: {[(r['model_name'], r['n']) for r in summary.get('by_model_name', [])[:12]]}")
        print(f"  successful inferences w/o offset: {summary.get('null_guessed_offset', '?')}")
        print(f"  rows with image reference: {summary.get('with_image_ref', '?')}")

    zips = sorted(BACKUP_DIR.glob("*.zip"))
    if args.images and zips:
        IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        for zp in zips:
            with zipfile.ZipFile(zp) as zf:
                names = zf.namelist()
                zf.extractall(IMAGES_DIR)
            manifest["images"] = {"archive": zp.name, "file_count": len(names)}
            print(f"\nUnzipped {zp.name}: {len(names)} files -> {IMAGES_DIR}")
    elif zips:
        print(f"\nNote: image archive(s) present but not unzipped "
              f"(re-run with --images): {[z.name for z in zips]}")

    manifest_path = INGEST_DIR / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2))
    print(f"\nManifest written to {manifest_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())