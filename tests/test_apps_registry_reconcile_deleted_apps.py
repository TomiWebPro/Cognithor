"""Regression pins for #348: discovery reconciles deleted app directories.

`AppRegistry.scan_apps_directory` used to be additive only: deleting an app
directory left its registry row behind, so agents and the frontend kept seeing
a capability with no handler. The scan is now a reconciliation pass that drops
rows whose directory vanished *inside the scanned apps root*.

The safety half matters as much as the pruning: a failed scan (missing apps
root, unreadable manifest, symlink refusal) must never wipe a valid registry.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from apps_service.database import AppRegistry
from log_service import DbLogHandler


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved

_MANIFEST = (
    "MANIFEST = {{\n"
    "    'app_id': '{app_id}',\n"
    "    'name': '{name}',\n"
    "    'description': 'probe app',\n"
    "    'version': '1.0.0',\n"
    "    'author': 'test',\n"
    "    'icon': 'P',\n"
    "    'parameters': [],\n"
    "    'outputs': [],\n"
    "}}\n"
)


def _write_app(apps_dir: Path, app_id: str) -> Path:
    app_dir = apps_dir / app_id
    app_dir.mkdir(parents=True)
    (app_dir / "manifest.py").write_text(
        _MANIFEST.format(app_id=app_id, name=app_id.replace("_", " ").title()),
        encoding="utf-8",
    )
    return app_dir


def _registry(tmp_path: Path):
    services, _agent_id = make_services(tmp_path)
    return services, AppRegistry(svc=services["svc"])


def test_deleted_app_directory_is_pruned_from_registry(tmp_path: Path) -> None:
    apps_dir = tmp_path / "apps"
    app_dir = _write_app(apps_dir, "probe_one")

    services, registry = _registry(tmp_path)
    try:
        registry.scan_apps_directory(str(apps_dir))
        assert registry.get_app("probe_one") is not None

        shutil.rmtree(app_dir)
        registry.scan_apps_directory(str(apps_dir))

        assert registry.get_app("probe_one") is None
        assert registry.last_reconciliation["removed"] == ["probe_one"]
        assert registry.last_reconciliation["skipped"] is False
    finally:
        stop_services(services)


def test_missing_apps_root_does_not_wipe_registry(tmp_path: Path) -> None:
    apps_dir = tmp_path / "apps"
    _write_app(apps_dir, "probe_kept")

    services, registry = _registry(tmp_path)
    try:
        registry.scan_apps_directory(str(apps_dir))
        assert registry.get_app("probe_kept") is not None

        # A vanished/unmounted apps root is a failed scan, not a deletion.
        shutil.move(str(apps_dir), str(tmp_path / "apps_moved"))
        registry.scan_apps_directory(str(apps_dir))

        assert registry.get_app("probe_kept") is not None
        assert registry.last_reconciliation["skipped"] is True
        assert registry.last_reconciliation["removed"] == []
    finally:
        stop_services(services)


def test_broken_manifest_keeps_row_until_directory_is_gone(tmp_path: Path) -> None:
    apps_dir = tmp_path / "apps"
    app_dir = _write_app(apps_dir, "probe_broken")

    services, registry = _registry(tmp_path)
    try:
        registry.scan_apps_directory(str(apps_dir))
        assert registry.get_app("probe_broken") is not None

        # Temporary scan failure: the directory still exists, so keep the row.
        (app_dir / "manifest.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")
        registry.scan_apps_directory(str(apps_dir))
        assert registry.get_app("probe_broken") is not None
        assert registry.last_reconciliation["removed"] == []

        # Once the directory itself is gone, the stale row is reconciled away.
        shutil.rmtree(app_dir)
        registry.scan_apps_directory(str(apps_dir))
        assert registry.get_app("probe_broken") is None
        assert registry.last_reconciliation["removed"] == ["probe_broken"]
    finally:
        stop_services(services)


def test_row_outside_scanned_root_is_never_pruned(tmp_path: Path) -> None:
    apps_dir = tmp_path / "apps"
    apps_dir.mkdir()
    external = _write_app(tmp_path / "external_apps", "probe_external")

    services, registry = _registry(tmp_path)
    try:
        registry.scan_apps_directory(str(tmp_path / "external_apps"))
        assert registry.get_app("probe_external") is not None

        # Scanning a different root must not touch registrations from another one.
        registry.scan_apps_directory(str(apps_dir))
        assert registry.get_app("probe_external") is not None

        shutil.rmtree(external)
        registry.scan_apps_directory(str(apps_dir))
        assert registry.get_app("probe_external") is not None
    finally:
        stop_services(services)
