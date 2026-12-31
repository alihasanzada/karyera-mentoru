from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from sqlite_snapshot import snapshot
from test_account_otp import database_client
from test_api import signup


def test_archiving_captures_committed_wal_and_leaves_source_intact(tmp_path):
    original = tmp_path / "origin.sqlite"
    archive = tmp_path / "archive.sqlite"
    restored = tmp_path / "restored.sqlite"
    with closing(sqlite3.connect(original)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("CREATE TABLE records (name TEXT)")
        db.execute("INSERT INTO records VALUES ('synthetic original')")
        db.commit()
        assert original.with_suffix(".sqlite-wal").stat().st_size > 0
        snapshot(original, archive)
        db.execute("DELETE FROM records")
        db.commit()
        snapshot(archive, restored)
        assert not db.execute("SELECT name FROM records").fetchall()
    with closing(sqlite3.connect(restored)) as copy:
        assert copy.execute("SELECT name FROM records").fetchall() == [("synthetic original",)]


def test_snapshot_restores_real_beta_records_and_account_isolation(tmp_path):
    original, archive, restored = (tmp_path / name for name in ("active.sqlite", "backup.sqlite", "restore.sqlite"))
    with database_client(original) as (client, _):
        owner = signup(client, "restore-owner@example.test")
        other = signup(client, "restore-other@example.test")
        response = client.post("/api/applications", cookies=owner,
                               json={"company": "Synthetic company", "position": "Analyst"})
        assert response.status_code == 201
        identifier = response.json()["id"]
        snapshot(original, archive)
        assert client.delete(f"/api/applications/{identifier}", cookies=owner).status_code == 200
    script = Path(__file__).resolve().parents[1] / "sqlite_snapshot.py"
    run = subprocess.run([sys.executable, str(script), str(archive), str(restored)],
                         capture_output=True, text=True, timeout=15)
    assert run.returncode == 0, run.stderr
    with database_client(restored) as (client, _):
        applications = client.get("/api/applications", cookies=owner)
        assert applications.status_code == 200
        assert [row["id"] for row in applications.json()] == [identifier]
        assert client.get("/api/applications", cookies=other).json() == []


def test_cli_refuses_to_overwrite_and_discards_failed_copy(tmp_path):
    script = Path(__file__).resolve().parents[1] / "sqlite_snapshot.py"
    source = tmp_path / "broken.sqlite"
    source.write_bytes(b"not SQLite")
    occupied = tmp_path / "occupied.sqlite"
    occupied.write_bytes(b"keep")
    failed = tmp_path / "failed.sqlite"
    for target in (occupied, failed):
        run = subprocess.run([sys.executable, str(script), str(source), str(target)],
                             capture_output=True, text=True, timeout=15)
        assert run.returncode == 1
        assert "Snapshot failed" in run.stderr
    assert occupied.read_bytes() == b"keep"
    assert not failed.exists()
    assert not list(tmp_path.glob(".sqlite-snapshot-*"))


def test_snapshot_rejects_destination_journal_from_another_database(tmp_path):
    original = tmp_path / "origin.sqlite"
    with closing(sqlite3.connect(original)) as db:
        db.execute("CREATE TABLE records (id INTEGER)")
    destination = tmp_path / "restore.sqlite"
    journal = tmp_path / "restore.sqlite-wal"
    journal.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        snapshot(original, destination)
    assert journal.read_bytes() == b"keep"
    assert not destination.exists()
