"""Unit tests for run_all's canonical-DB bootstrap.

The contract under test: the *runner* is responsible for making the canonical
artifact exist before any experiment opens a connection, and ``db.connect()``
still refuses to create one. These tests exercise :func:`run_all.ensure_canonical_db`
against synthetic source DBs — no real dataset, no image archive.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta

import pytest

import run_all
from stream_analysis import db_writer, loader, paths
from tests.conftest import T0, _make_db, _row


@pytest.fixture
def bootstrapped(tmp_path, monkeypatch):
    """Point the library at a tmp ingest dir with synthetic sources only.

    Unlike ``synthetic_dbs``, this does *not* export a canonical DB — that is
    the thing under test. Returns the ingest dir.
    """
    ingest = tmp_path / "ingest"
    ingest.mkdir()
    prod_rows = [
        _row(T0, "local", "3:00", parsed=T0 + timedelta(minutes=1), offset=1,
             accurate=True),
        _row(T0, "gemini", "3:05", parsed=T0 + timedelta(minutes=5), offset=5,
             accurate=True),
    ]
    dev_rows = [
        _row(T0, "openai", "3:00", parsed=T0 + timedelta(minutes=3), offset=3,
             accurate=True),
    ]
    _make_db(ingest / "prod_inference.db", prod_rows)
    _make_db(ingest / "dev_inference.db", dev_rows)

    monkeypatch.setattr(paths, "INGEST_DIR", ingest)
    monkeypatch.setattr(paths, "PROD_DB", ingest / "prod_inference.db")
    monkeypatch.setattr(paths, "DEV_DB", ingest / "dev_inference.db")
    monkeypatch.setattr(paths, "CANONICAL_DB", ingest / "canonical_inference.db")
    return ingest


def test_reuses_existing_canonical_db(bootstrapped, capsys):
    """An existing, readable export is reused — never silently rebuilt."""
    canonical = bootstrapped / "canonical_inference.db"
    con = sqlite3.connect(canonical)
    con.execute(f"CREATE TABLE {paths.CANONICAL_TABLE} (id INTEGER PRIMARY KEY)")
    con.execute(f"INSERT INTO {paths.CANONICAL_TABLE} DEFAULT VALUES")
    con.commit()
    con.close()

    rebuilt, rows = run_all.ensure_canonical_db(write=True)

    assert rebuilt is False
    assert rows == 1
    assert "reusing, not rebuilding" in capsys.readouterr().out


def test_exports_when_missing(bootstrapped, capsys):
    """A missing export is rebuilt from the sources when --write is given."""
    assert not paths.CANONICAL_DB.exists()

    rebuilt, rows = run_all.ensure_canonical_db(write=True)

    assert rebuilt is True
    assert rows == 3  # both synthetic rows survive the canonical filter
    assert paths.CANONICAL_DB.exists()
    out = capsys.readouterr().out
    assert "exporting from" in out and "exported canonical DB" in out


def test_dry_run_does_not_write(bootstrapped, capsys):
    """Without --write the bootstrap reports and leaves the disk untouched."""
    rebuilt, rows = run_all.ensure_canonical_db(write=False)

    assert rebuilt is False
    assert rows is None
    assert not paths.CANONICAL_DB.exists()
    assert "dry run" in capsys.readouterr().out


def test_missing_sources_reports_and_defers(bootstrapped, capsys):
    """No sources means nothing to rebuild from; the experiment reports it."""
    paths.PROD_DB.unlink()

    rebuilt, rows = run_all.ensure_canonical_db(write=True)

    assert rebuilt is False
    assert rows is None
    assert not paths.CANONICAL_DB.exists()
    assert "source(s) missing" in capsys.readouterr().err


def test_empty_existing_db_is_treated_as_absent(bootstrapped, capsys):
    """A zero-row export is not a usable artifact — rebuild it."""
    canonical = bootstrapped / "canonical_inference.db"
    con = sqlite3.connect(canonical)
    con.execute(f"CREATE TABLE {paths.CANONICAL_TABLE} (id INTEGER PRIMARY KEY)")
    con.commit()
    con.close()

    rebuilt, rows = run_all.ensure_canonical_db(write=True)

    assert rebuilt is True
    assert rows == 3
    assert "empty (0 rows)" in capsys.readouterr().out


def test_corrupt_existing_db_is_treated_as_absent(bootstrapped, capsys):
    """An unreadable file (not a SQLite DB) reads as absent, not as an error."""
    paths.CANONICAL_DB.write_bytes(b"this is not a sqlite database")

    rebuilt, rows = run_all.ensure_canonical_db(write=True)

    assert rebuilt is True
    assert rows == 3
    assert "unreadable or has no rows" in capsys.readouterr().out


def test_connect_still_refuses_without_the_artifact(tmp_path, monkeypatch):
    """The bootstrap does not weaken db.connect()'s fail-loud contract."""
    monkeypatch.setattr(paths, "CANONICAL_DB", tmp_path / "nope" / "canonical.db")
    with pytest.raises(FileNotFoundError):
        loader.connect()
