"""CLI ``--encrypt`` / ``--no-encrypt`` reach the served app (#475).

The non-interactive launch path builds the app explicitly from the resolved
``use_encryption`` value (like the interactive branch) and serves that object
instead of the import-time ``api_service.main:app`` — the banner and the
served app can no longer disagree. The startup guard probes the same driver
set ``secure_db_service`` accepts (``pysqlcipher3`` or ``sqlcipher3``) and
fails closed when ``--encrypt`` is requested but no driver is present, instead
of silently serving plaintext.

Observation smokes (agent.md rule 1: observe, don't assert wording): drive the
real ``server.main()`` with the display/config/uvicorn edges stubbed and READ
which app object uvicorn is handed versus the banner. Structural pins show the
shared driver probe and the fail-closed guard.
"""

from __future__ import annotations

import inspect
import sys
import types

import pytest

import api_service.database as dbmod
from app_check import ROOT
from cli_service import server


class _StubConfig:
    """Minimal ApiConfigManager stand-in — no DB is opened by main() path."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def get_all_config(self):
        return {"api_host": "127.0.0.1", "api_port": "4464"}

    @property
    def _svc(self):
        return self

    def is_degraded(self):
        return False

    degraded_reason = ""


def _drive(monkeypatch, flags, detected, cipher_available=True):
    """Run the real non-interactive main() and capture its observable edges."""
    seen = {"banner": None, "status": [], "warnings": [], "errors": [],
            "target": None, "target_is_string": None, "created_with": []}

    monkeypatch.setattr(sys, "argv", ["cli_service.server", *flags])
    if "--interactive" in flags:
        from cli_service import interactive
        monkeypatch.setattr(interactive, "interactive_main", lambda: True)
    monkeypatch.setattr(server, "PYSQLCIPHER_AVAILABLE", True, raising=False)
    monkeypatch.setattr(server, "CIPHER_AVAILABLE", cipher_available, raising=False)
    monkeypatch.setattr(server, "detect_db_encryption", lambda: detected)
    monkeypatch.setattr(server, "print_banner",
                        lambda subtitle="": seen.__setitem__("banner", subtitle))
    monkeypatch.setattr(server, "print_status_panel",
                        lambda items: seen.__setitem__("status", list(items)))
    monkeypatch.setattr(server, "print_warning",
                        lambda msg: seen["warnings"].append(msg))
    monkeypatch.setattr(server, "print_error",
                        lambda msg: seen["errors"].append(msg))
    monkeypatch.setattr(server, "print_empty", lambda: None)
    monkeypatch.setattr(dbmod, "ApiConfigManager", _StubConfig)

    import api_service.main as api_main

    def recording_create_app(**kwargs):
        seen["created_with"].append(kwargs)
        return object()

    monkeypatch.setattr(api_main, "create_app", recording_create_app)

    def fake_run(target, host=None, port=None):
        seen["target"] = target
        seen["target_is_string"] = isinstance(target, str)

    fake_uvicorn = types.ModuleType("uvicorn")
    fake_uvicorn.run = fake_run
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)

    server.main()
    return seen


def test_encrypt_flag_reaches_the_served_app_fix(monkeypatch):
    """#475 fixed: --encrypt builds use_encryption=True and serves it."""
    seen = _drive(monkeypatch, ["--encrypt"], detected=False)

    assert "encrypted" in (seen["banner"] or "")
    assert ("Encryption", "ENCRYPTED") in seen["status"]
    assert seen["target_is_string"] is False
    assert seen["created_with"] == [{"use_encryption": True}]
    assert seen["target"] is not None


def test_no_encrypt_flag_reaches_the_served_app_fix(monkeypatch):
    """#475 fixed: --no-encrypt on an encrypted DB serves a plaintext app."""
    seen = _drive(monkeypatch, ["--no-encrypt"], detected=True)

    assert "plain-text" in (seen["banner"] or "")
    assert ("Encryption", "plain-text") in seen["status"]
    assert seen["target_is_string"] is False
    assert seen["created_with"] == [{"use_encryption": False}]


def test_no_flag_still_follows_detection_fix(monkeypatch):
    """#475 fixed: without flags the served app follows detect_db_encryption."""
    seen = _drive(monkeypatch, [], detected=True)
    assert seen["created_with"] == [{"use_encryption": True}]
    seen = _drive(monkeypatch, [], detected=False)
    assert seen["created_with"] == [{"use_encryption": False}]


def test_encrypt_without_driver_fails_closed_fix(monkeypatch):
    """#475 fixed: --encrypt with no SQLCipher driver exits, never downgrades."""
    with pytest.raises(SystemExit) as exc:
        _drive(monkeypatch, ["--encrypt"], detected=False, cipher_available=False)
    assert exc.value.code == 2


def test_interactive_launch_honors_explicit_encryption(monkeypatch):
    seen = _drive(monkeypatch, ["--interactive", "--encrypt"], detected=False)
    assert seen["created_with"] == [{"use_encryption": True}]


def test_driver_probe_matches_service_layer_fix():
    """#475 fixed: one shared driver set — CLI no longer probes pysqlcipher3 only."""
    cli_src = (ROOT / "cli_service" / "server.py").read_text()
    assert "_import_cipher_driver" in cli_src
    assert "CIPHER_AVAILABLE = _cipher_driver_available()" in cli_src
    assert "Falling back to plain-text SQLite" not in cli_src
    assert "sys.exit(2)" in cli_src

    from secure_db_service.service import _import_cipher_driver
    assert "from sqlcipher3 import dbapi2" in inspect.getsource(_import_cipher_driver)

    assert 'uvicorn.run(\n        _app,' in cli_src
    assert '"api_service.main:app"' not in cli_src
