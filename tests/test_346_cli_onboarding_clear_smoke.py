"""CLI onboarding smoke: `cmd_clear` guards and removes service DBs (#346).

Issue #346 notes the externally facing CLI/onboarding paths have no maintained
pytest coverage. This smoke observes `cli_service.onboarding.cmd_clear`
end-to-end against a temp DATA_DIR: without ``force`` nothing is deleted; with
``force`` the databases plus ``-wal``/``-shm`` sidecars are removed and an
emptied data directory is dropped. No api_service/core edits; no issue status
flips.
"""

from __future__ import annotations

from pathlib import Path

import cli_service.onboarding as onboarding


def _patch_paths(monkeypatch, data_dir: Path) -> tuple[Path, Path]:
    db_a = data_dir / "cognithor.db"
    db_b = data_dir / "cognithor_logs.db"
    monkeypatch.setattr(onboarding, "DATA_DIR", data_dir)
    monkeypatch.setattr(onboarding, "DB_FILES", [db_a, db_b])
    return db_a, db_b


def test_clear_without_force_keeps_files(tmp_path, monkeypatch, capsys) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_a, db_b = _patch_paths(monkeypatch, data_dir)
    db_a.write_bytes(b"sqlite")
    db_b.write_bytes(b"sqlite")

    onboarding.cmd_clear(force=False)

    out = capsys.readouterr().out
    assert "Use --force (or -f) to confirm." in out
    assert db_a.exists(), "clear without force must not delete databases"
    assert db_b.exists(), "clear without force must not delete databases"
    assert data_dir.exists(), "clear without force must not remove DATA_DIR"


def test_clear_force_removes_dbs_sidecars_and_empty_dir(tmp_path, monkeypatch, capsys) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_a, db_b = _patch_paths(monkeypatch, data_dir)
    db_a.write_bytes(b"sqlite")
    db_b.write_bytes(b"sqlite")
    # WAL/SHM sidecars live next to the DB as <name>.db-wal / <name>.db-shm.
    (data_dir / "cognithor.db-wal").write_bytes(b"wal")
    (data_dir / "cognithor.db-shm").write_bytes(b"shm")
    (data_dir / "cognithor_logs.db-wal").write_bytes(b"wal")

    onboarding.cmd_clear(force=True)

    out = capsys.readouterr().out
    assert "removed 2 database file(s)" in out
    assert not db_a.exists(), "main DB file must be removed"
    assert not db_b.exists(), "main DB file must be removed"
    assert not (data_dir / "cognithor.db-wal").exists(), "WAL sidecar must be removed"
    assert not (data_dir / "cognithor.db-shm").exists(), "SHM sidecar must be removed"
    assert not (data_dir / "cognithor_logs.db-wal").exists(), "WAL sidecar must be removed"
    assert not data_dir.exists(), "emptied DATA_DIR must be removed"
