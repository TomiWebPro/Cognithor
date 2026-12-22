"""Q22: Connection Info must not silently rotate the login password.

Opening the panel used to generate a frontend password (and overwrite
``api_users.hashed_password``) without asking. The console now asks first and
says what the generated password becomes.
"""
from __future__ import annotations

from cli_service import interactive


class _FakeSvc:
    def __init__(self) -> None:
        self.executed: list[tuple[str, tuple | None]] = []

    def execute(self, sql: str, params=None):
        self.executed.append((sql, params))


class _FakeConfigMgr:
    def __init__(self, cfg: dict | None = None) -> None:
        self.cfg = dict(cfg or {})
        self._svc = _FakeSvc()

    def get_config(self, key: str):
        return self.cfg.get(key)


def test_existing_password_is_returned_untouched() -> None:
    mgr = _FakeConfigMgr({"frontend_password": "already-set"})
    assert interactive._resolve_frontend_password(mgr, "admin") == "already-set"
    assert mgr._svc.executed == []


def test_declining_does_not_generate_or_rotate(monkeypatch) -> None:
    mgr = _FakeConfigMgr()
    asked: list[bool] = []
    hints: list[str] = []
    monkeypatch.setattr(
        interactive, "confirm",
        lambda msg, default=True: asked.append(default) or False)
    monkeypatch.setattr(interactive, "print_hint", lambda msg: hints.append(msg))

    assert interactive._resolve_frontend_password(mgr, "admin") is None
    assert mgr._svc.executed == []
    assert asked == [True]  # the safe default is yes, but the user chose no
    assert hints and "passkey" in hints[0]


def test_accepting_generates_and_rotates_with_an_explicit_message(monkeypatch) -> None:
    mgr = _FakeConfigMgr()
    infos: list[str] = []
    monkeypatch.setattr(interactive, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(interactive, "print_info", lambda msg: infos.append(msg))

    password = interactive._resolve_frontend_password(mgr, "admin")
    assert password and len(password) >= 16
    assert len(mgr._svc.executed) == 2
    insert_sql, insert_params = mgr._svc.executed[0]
    assert "api_config" in insert_sql
    assert insert_params == ("frontend_password", password)
    update_sql, update_params = mgr._svc.executed[1]
    assert "hashed_password" in update_sql
    assert update_params[1] == "admin"
    assert "login password" in infos[0] and "admin" in infos[0]
