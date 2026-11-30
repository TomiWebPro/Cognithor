"""CLI ``--encrypt`` / ``--no-encrypt`` only repaint the banner (#475).

Issue #475: the normal (non-interactive) launch path computes ``use_encryption``
from the flags at ``cli_service/server.py:224-234`` but that value is used only
for the status banner (and a throwaway config manager). The app uvicorn serves
is the import-time ``api_service.main.app``, built from
``detect_db_encryption()`` at ``api_service/main.py:151-155`` — the flags never
reach app creation. The startup guard also probes only ``pysqlcipher3``
(``server.py:35-40``) although ``secure_db_service`` accepts ``sqlcipher3`` too,
so ``--encrypt`` silently downgrades to plaintext on a sqlcipher3-only host.

Observation smokes (agent.md rule 1: observe, don't assert wording): drive the
real ``server.main()`` with the display/config/uvicorn edges stubbed and READ
what the banner claims versus which app object uvicorn is handed. Structural
pins show the driver-set drift and that the import-time app ignores the flags.
Pinned as a KNOWN BASELINE so a fix flips these pins. No API/CLI/core edits.
"""

from __future__ import annotations

import inspect
import sys
import types
from pathlib import Path

import api_service.database as dbmod
import pytest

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


def _drive(monkeypatch, flags, detected):
    """Run the real non-interactive main() and capture its observable edges."""
    seen = {"banner": None, "status": [], "warnings": [], "target": None,
            "target_is_string": None}

    monkeypatch.setattr(sys, "argv", ["cli_service.server", *flags])
    # Simulate a host where a supported driver is present so the stale guard
    # does not downgrade before we can observe the flag/banner path.
    monkeypatch.setattr(server, "PYSQLCIPHER_AVAILABLE", True, raising=False)
    monkeypatch.setattr(server, "detect_db_encryption", lambda: detected)
    monkeypatch.setattr(server, "print_banner",
                        lambda subtitle="": seen.__setitem__("banner", subtitle))
    monkeypatch.setattr(server, "print_status_panel",
                        lambda items: seen.__setitem__("status", list(items)))
    monkeypatch.setattr(server, "print_warning",
                        lambda msg: seen["warnings"].append(msg))
    monkeypatch.setattr(server, "print_empty", lambda: None)
    monkeypatch.setattr(dbmod, "ApiConfigManager", _StubConfig)

    # Import-time app: a sentinel module so no real api_service.main is built.
    fake_main = types.ModuleType("api_service.main")
    fake_main.app = object()
    monkeypatch.setitem(sys.modules, "api_service.main", fake_main)

    def fake_run(target, host=None, port=None):
        seen["target"] = target
        seen["target_is_string"] = isinstance(target, str)

    fake_uvicorn = types.ModuleType("uvicorn")
    fake_uvicorn.run = fake_run
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)

    server.main()
    return seen, fake_main


def test_flag_honored_in_banner_but_served_app_ignores_it_known_baseline(monkeypatch):
    """KNOWN BASELINE (#475): --encrypt relabels, uvicorn serves import-time app."""
    seen, fake_main = _drive(monkeypatch, ["--encrypt"], detected=False)

    assert "encrypted" in (seen["banner"] or "")
    assert ("Encryption", "ENCRYPTED") in seen["status"]
    # The served target is the import-time module app, never an app object
    # built from the CLI's use_encryption value.
    assert seen["target"] == "api_service.main:app"
    assert seen["target_is_string"] is True
    assert fake_main.app is not seen["target"]


def test_no_encrypt_reverse_case_also_only_relabels_known_baseline(monkeypatch):
    """KNOWN BASELINE (#475): --no-encrypt on an encrypted DB says plain-text."""
    seen, _ = _drive(monkeypatch, ["--no-encrypt"], detected=True)

    assert "plain-text" in (seen["banner"] or "")
    assert ("Encryption", "plain-text") in seen["status"]
    assert seen["target"] == "api_service.main:app"


def test_driver_probe_and_import_time_app_contract_known_baseline():
    """KNOWN BASELINE (#475): single-driver probe; app built from DB state."""
    cli_src = (ROOT / "cli_service" / "server.py").read_text()
    assert "from pysqlcipher3 import dbapi2 as _pysqlcipher" in cli_src
    # The wider supported driver set never reaches the CLI probe.
    assert "from sqlcipher3" not in cli_src
    assert "import sqlcipher3" not in cli_src

    from secure_db_service.service import _import_cipher_driver
    assert "from sqlcipher3 import dbapi2" in inspect.getsource(_import_cipher_driver)

    main_src = (ROOT / "api_service" / "main.py").read_text()
    assert "use_enc = detect_db_encryption()" in main_src
    assert "app = create_app(use_encryption=use_enc)" in main_src

    start = cli_src.index("if args.no_encrypt:")
    body = cli_src[start:cli_src.index("import uvicorn", start)]
    assert "create_app(" not in body  # flags never build the served app
    assert 'uvicorn.run(\n        "api_service.main:app"' in cli_src
