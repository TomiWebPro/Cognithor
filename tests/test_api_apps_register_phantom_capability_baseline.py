"""POST /apps registers a phantom capability with no handler, bypassing the manifest+handler contract (#330).

``register_app`` (``api_service/routers/apps_router.py:75-112``) builds an app
from a JSON payload alone, stamps ``manifest.type = "custom"`` and inserts a
registry row. ``AppRegistry.register_app`` (``apps_service/database.py:111-132``)
hard-codes ``is_available = 1`` without ever checking that an on-disk
``apps/<id>/manifest.py`` or ``handler.py`` exists. Discovery only imports
``apps/<id>/handler.py`` off disk (``core/app/app_manager.py:459-504``) and no
code anywhere loads a handler for ``type="custom"``. The phantom is still
installable and listed in ``__list_apps__`` (``core/app/list_apps.py:31,58``)
but ``execute`` can never produce a result (``core/agent/runner.py:754-764``).

COORDINATION.md:23 forbids api_service edits for builders, so this file only
*observes* the shipped route/registry with recording stand-ins — no real DB and
no network. Observation smokes: structural facts (no file check, literal
available flag, disk-only discovery) plus functional calls whose custom manifest
flows straight through. Pinned as a KNOWN BASELINE so a fix that validates the
on-disk contract flips these.
"""

from __future__ import annotations

import asyncio
import inspect
from pathlib import Path

from api_service.routers.apps_router import register_app
from app_check import ROOT
from apps_service import AppManifest, AppRecord
from apps_service.database import AppRegistry
from core.app.app_manager import AppTabManager

PHANTOM = "phantom-no-handler-330"
PAYLOAD = {"app_id": PHANTOM, "name": "Phantom Tool"}


class _RecordingRegistry:
    """Recording stand-in for AppRegistry — the route's manifest is captured."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def register_app(self, manifest, directory=None) -> AppRecord:
        self.calls.append((manifest, directory))
        # Mirror the real row: available is asserted regardless of any files.
        return AppRecord(
            app_id=manifest.app_id, name=manifest.name,
            type=getattr(manifest, "type", "builtin"),
            is_available=True, directory=directory,
        )


class _RecordingSvc:
    """Recording stand-in for SecureDbService — no DB or filesystem access."""

    def __init__(self) -> None:
        self.executes: list[tuple[str, tuple]] = []
        self.row = {
            "id": 1, "app_id": PHANTOM, "name": "Phantom Tool", "description": "",
            "version": "1.0.0", "author": "custom", "type": "custom", "icon": "◆",
            "manifest": "{}", "directory": None, "is_available": 1,
            "requires_confirmation": 0, "timeout_seconds": 30,
            "created_at": "now", "updated_at": "now",
        }

    def execute_script(self, sql: str) -> None:
        pass

    def execute(self, sql: str, params: tuple = ()) -> None:
        self.executes.append((sql, params))

    def query_one(self, sql: str, params: tuple = ()) -> dict:
        return dict(self.row)


def test_route_stamps_custom_without_checking_any_files() -> None:
    """KNOWN BASELINE (#330): no manifest.py/handler.py contract check."""
    src = inspect.getsource(register_app)
    assert 'manifest.type = "custom"' in src
    assert "handler.py" not in src
    assert "manifest.py" not in src
    assert "exists()" not in src
    assert "Path(" not in src


def test_payload_alone_registers_an_available_custom_app() -> None:
    """KNOWN BASELINE (#330): the route hands a custom manifest straight on."""
    reg = _RecordingRegistry()
    out = asyncio.run(register_app(dict(PAYLOAD), reg, "any-jwt-holder"))

    assert len(reg.calls) == 1
    manifest, directory = reg.calls[0]
    assert manifest.type == "custom"
    assert manifest.app_id == PHANTOM
    assert directory is None
    assert out["is_available"] is True
    # No on-disk app exists for the id the route just made available.
    assert not (Path(ROOT) / "apps" / PHANTOM).exists()


def test_db_registry_binds_literal_available_without_a_handler() -> None:
    """KNOWN BASELINE (#330): INSERT hard-codes is_available = 1, no file scan."""
    src = inspect.getsource(AppRegistry.register_app)
    assert "manifest.type if hasattr(manifest, 'type')" in src
    assert "handler" not in src
    assert "exists()" not in src
    assert ".py" not in src

    svc = _RecordingSvc()
    registry = AppRegistry(svc)
    manifest = AppManifest(app_id=PHANTOM, name="Phantom Tool")
    manifest.type = "custom"
    rec = registry.register_app(manifest, directory=None)

    inserts = [p for s, p in svc.executes
               if s.lstrip().startswith("INSERT INTO apps")]
    assert len(inserts) == 1
    # Column order: ..., manifest, directory, is_available, requires_confirmation ...
    assert inserts[0][9] == 1
    assert rec.is_available is True
    assert rec.type == "custom"


def test_discovery_only_loads_handlers_from_disk_never_custom_rows() -> None:
    """KNOWN BASELINE (#330): scan_app_handlers has no custom loader."""
    src = inspect.getsource(AppTabManager.scan_app_handlers)
    assert 'entry / "handler.py"' in src
    assert "handler_path.exists()" in src
    assert "custom" not in src
    assert "app_registry" not in src
