"""Shared fixtures for the analysis library tests.

Builds a tiny synthetic pair of source DBs (prod + dev) in a tmp directory so
the loader and data layer can be tested without touching the real 170k-row
dataset or the 21 GB image archive. The synthetic data mirrors the real schema
and the canonical-filter edge cases (a stray no-image row, an out-of-scope
provider).

The library resolves its source paths from module-level constants in
``stream_analysis.paths``; the fixture monkeypatches those to point at the tmp
directory. ``stream_analysis`` itself comes from the uv workspace editable
install (see root ``pyproject.toml`` / ``AGENTS.md``) — no sys.path games here.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

SCHEMA = """
CREATE TABLE inference_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reference_system_time TIMESTAMP NOT NULL,
    model_name TEXT NOT NULL,
    provider_family TEXT NOT NULL,
    time_guess TEXT NOT NULL,
    inference_failure BOOLEAN NOT NULL DEFAULT 0,
    captured_image_filename TEXT,
    parsed_time TIMESTAMP,
    guessed_offset_minutes INTEGER,
    is_accurate BOOLEAN NOT NULL DEFAULT 0,
    webcam_model TEXT,
    clock_model TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

T0 = datetime(2026, 8, 7, 15, 0, 0, tzinfo=timezone.utc)

#: Sentinel for "derive the image filename from the capture timestamp", so
#: rows of the same capture share one image file and distinct captures get
#: distinct files — mirroring the real corpus, where (provider, image) is
#: unique and one capture is classified by up to four providers.
_AUTO = object()


def _row(ts, provider, guess, parsed=None, offset=None, accurate=False,
         failure=False, image=_AUTO):
    if image is _AUTO:
        image = f"clock_{ts:%Y%m%dT%H%M%S}.png"
    return (ts.isoformat(), provider, provider, guess, int(failure), image,
            parsed.isoformat() if parsed else None, offset, int(accurate),
            "Logitech C920", "Analog Wall Clock")


def _make_db(path: Path, rows: list[tuple]) -> None:
    con = sqlite3.connect(path)
    con.execute(SCHEMA)
    con.executemany(
        "INSERT INTO inference_results (reference_system_time, model_name, provider_family, "
        "time_guess, inference_failure, captured_image_filename, parsed_time, "
        "guessed_offset_minutes, is_accurate, webcam_model, clock_model) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    con.commit()
    con.close()


@pytest.fixture
def synthetic_dbs(tmp_path, monkeypatch):
    """Point the library at a tmp ingest dir with synthetic prod/dev DBs.

    Returns (ingest_dir, expected) where ``expected`` describes what the
    canonical loader should keep.
    """
    from stream_analysis import db_writer, paths as pathsmod

    ingest = tmp_path / "ingest"
    ingest.mkdir()

    # prod: clean rows for local + gemini
    prod_rows = [
        _row(T0, "local", "3:00", parsed=T0 + timedelta(minutes=1), offset=1, accurate=True),
        _row(T0, "gemini", "3:05", parsed=T0 + timedelta(minutes=5), offset=5, accurate=True),
        _row(T0 + timedelta(minutes=1), "local", "3:02", parsed=T0 + timedelta(minutes=2),
             offset=2, accurate=True),
    ]
    # dev: a stray no-image test row, an out-of-scope provider, and clean rows
    dev_rows = [
        _row(T0 - timedelta(days=1), "local", "3:15", parsed=T0 - timedelta(days=1),
             offset=30, image=None),                      # stray test row -> dropped
        _row(T0, "gpt-test", "9:00", parsed=T0, offset=0, accurate=True),  # wrong provider -> dropped
        _row(T0 + timedelta(minutes=2), "openai", "3:00", parsed=T0 + timedelta(minutes=3),
             offset=3, accurate=True),
        _row(T0 + timedelta(minutes=2), "claude", "2:50", parsed=T0 + timedelta(minutes=2),
             offset=-2, accurate=True),                   # negative (early) error
        # Reference 15:03, parsed 14:54 → signed error exactly -9 min (just
        # outside the ±5 tolerance, so is_accurate must be 0 — keeps the
        # integrity check honest). parsed is defined as ref - 9min so the
        # asserted value and the metric's computation agree by construction.
        _row(T0 + timedelta(minutes=3), "local", "2:54",
             parsed=T0 + timedelta(minutes=3) - timedelta(minutes=9),
             offset=9, accurate=False),
    ]
    _make_db(ingest / "prod_inference.db", prod_rows)
    _make_db(ingest / "dev_inference.db", dev_rows)

    # Redirect the library at the synthetic DBs. monkeypatch restores the real
    # paths automatically when the fixture tears down.
    monkeypatch.setattr(pathsmod, "INGEST_DIR", ingest)
    monkeypatch.setattr(pathsmod, "PROD_DB", ingest / "prod_inference.db")
    monkeypatch.setattr(pathsmod, "DEV_DB", ingest / "dev_inference.db")
    canonical = ingest / "canonical_inference.db"
    monkeypatch.setattr(pathsmod, "CANONICAL_DB", canonical)
    monkeypatch.setattr(pathsmod, "REPORTS_DIR", tmp_path / "reports")

    # Export the synthetic pair through the library's own one-off export so the
    # tests exercise the same canonical DB the experiments read (db.connect()
    # prefers it when present).
    db_writer.export_canonical_db(canonical, write=True)

    yield ingest, {
        "kept": 6,          # 3 prod + 3 clean dev (stray + wrong-provider dropped)
        "dropped": 2,
        "providers": {"local", "gemini", "openai", "claude"},
    }
