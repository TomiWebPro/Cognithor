"""The encryption conversion CLI must toggle each database exactly once.

``encrypt_databases()`` / ``decrypt_databases()`` used to toggle the main DB
twice (the config manager and the tracker share ``data/cognithor.db``). The
second toggle reopened the already-converted file in the old mode and aborted
with ``sqlite3.DatabaseError: file is not a database``, so the log DB was never
converted and the command exited 1 - reproduced 2026-12-20 on a throwaway
plain-text deployment (Q26). These tests pin the per-DB call count.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from secure_db_service import decrypt as dec
from secure_db_service import encrypt as enc
from secure_db_service import key_manager


class _Svc:
    def __init__(self, path: Path, calls: list) -> None:
        self.db_path = Path(path)
        self._calls = calls

    def toggle_encryption(self, enable: bool, cb=None) -> bool:
        self._calls.append(("toggle", str(self.db_path), enable))
        return True


class _Tracker:
    def __init__(self, path: Path, log_path: Path, calls: list) -> None:
        self.db_path = Path(path)
        self._calls = calls
        self.log = SimpleNamespace(db=_Svc(log_path, calls))

    def toggle_encryption(self, enable: bool, cb=None) -> bool:
        self._calls.append(("toggle", str(self.db_path), enable))
        return True


class _Config:
    def __init__(self, path: Path, calls: list) -> None:
        self.db_path = Path(path)
        self._calls = calls
        self._svc = SimpleNamespace(service_name="cognithor", key_name="db_key")

    def toggle_encryption(self, enable: bool, cb=None) -> bool:
        self._calls.append(("toggle", str(self.db_path), enable))
        return True

    def set_config(self, key: str, value: str) -> None:
        self._calls.append(("set_config", key, value))


def test_encrypt_toggles_a_shared_main_db_once(tmp_path) -> None:
    calls: list = []
    main, logs = tmp_path / "cognithor.db", tmp_path / "cognithor_logs.db"
    enc.encrypt_databases(_Config(main, calls), _Tracker(main, logs, calls))
    assert calls.count(("toggle", str(main), True)) == 1
    assert calls.count(("toggle", str(logs), True)) == 1
    assert ("set_config", "database_encryption_enabled", "true") in calls


def test_encrypt_still_toggles_a_distinct_tracker_db(tmp_path) -> None:
    calls: list = []
    main, other = tmp_path / "cognithor.db", tmp_path / "tracker.db"
    logs = tmp_path / "cognithor_logs.db"
    enc.encrypt_databases(_Config(main, calls), _Tracker(other, logs, calls))
    assert calls.count(("toggle", str(main), True)) == 1
    assert calls.count(("toggle", str(other), True)) == 1
    assert calls.count(("toggle", str(logs), True)) == 1


def test_decrypt_toggles_a_shared_main_db_once(tmp_path, monkeypatch) -> None:
    calls: list = []
    monkeypatch.setattr(key_manager, "delete_key",
                        lambda **kw: calls.append(("delete_key",)))
    main, logs = tmp_path / "cognithor.db", tmp_path / "cognithor_logs.db"
    dec.decrypt_databases(_Config(main, calls), _Tracker(main, logs, calls))
    assert calls.count(("toggle", str(main), False)) == 1
    assert calls.count(("toggle", str(logs), False)) == 1
    assert ("set_config", "database_encryption_enabled", "false") in calls
    assert ("delete_key",) in calls
