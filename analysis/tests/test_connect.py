"""Unit tests for loader.connect — the canonical-dataset read contract.

Reads must come from the exported canonical DB (the artifact), at the expected
location by default or a caller-supplied alternate, and must fail loudly when
it does not exist rather than silently re-deriving a union of the sources.
Self-contained: builds a minimal canonical DB in a tmp dir (the synthetic
source-DB fixture arrives with the loader tests).
"""

from __future__ import annotations

import sqlite3

import pytest

from stream_analysis import loader, paths


def _write_minimal_canonical(path) -> None:
    con = sqlite3.connect(path)
    con.execute(
        f"CREATE TABLE {paths.CANONICAL_TABLE} ("
        "id INTEGER PRIMARY KEY, provider_family TEXT, captured_image_filename TEXT)"
    )
    con.execute(
        f"INSERT INTO {paths.CANONICAL_TABLE} (provider_family, captured_image_filename) "
        "VALUES ('local', 'a.png')"
    )
    con.commit()
    con.close()


def test_connect_reads_default_location(tmp_path, monkeypatch):
    canonical = tmp_path / "canonical_inference.db"
    _write_minimal_canonical(canonical)
    monkeypatch.setattr(paths, "CANONICAL_DB", canonical)

    con = loader.connect()
    try:
        assert con.execute("SELECT COUNT(*) FROM inferences").fetchone()[0] == 1
        assert con.execute("SELECT source_db FROM inferences").fetchone()[0] == "canonical"
    finally:
        con.close()


def test_connect_accepts_alternate_location(tmp_path):
    alt = tmp_path / "elsewhere" / "canonical.db"
    alt.parent.mkdir()
    _write_minimal_canonical(alt)

    con = loader.connect(alt)
    try:
        assert con.execute("SELECT COUNT(*) FROM inferences").fetchone()[0] == 1
    finally:
        con.close()


def test_connect_missing_raises_with_export_hint(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "CANONICAL_DB", tmp_path / "nope" / "canonical_inference.db")
    with pytest.raises(FileNotFoundError, match="reintegration.run --write"):
        loader.connect()


def test_connect_is_read_only(tmp_path, monkeypatch):
    canonical = tmp_path / "canonical_inference.db"
    _write_minimal_canonical(canonical)
    monkeypatch.setattr(paths, "CANONICAL_DB", canonical)

    con = loader.connect()
    try:
        with pytest.raises(sqlite3.OperationalError):
            con.execute(f"UPDATE {paths.CANONICAL_TABLE} SET provider_family='x' WHERE id=0")
    finally:
        con.close()
