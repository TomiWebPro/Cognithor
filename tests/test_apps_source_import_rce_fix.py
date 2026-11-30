"""Regression pins for #288: app source is not agent-writable / agent-importable.

Two controls are exercised here:

* `apps/_lib/path_guard.service_path_error` denies the imported source tree
  (`apps/`, `core/`, services, root `.py`, `data/`, `.git/`, key names) to the
  writing apps, independent of per-agent `fs_allow_roots`.
* the `apps_service.source_guard.source_file_import_error` boundary refuses to
  `exec_module` a symlink-redirected source / an app directory outside the
  scanned apps root, for both discovery paths.

No test writes into the real repository: `path_guard._PROJECT_ROOT` is pinned to
a temp repo and the process CWD is moved there.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from apps._lib import path_guard
from apps.edit_file.handler import execute_edit_file
from apps.patch_apply.handler import execute_patch_apply
from apps.write_to_file.handler import execute_write_file
from apps_service.database import AppRegistry
from apps_service.source_guard import source_file_import_error
from core.app.app_manager import AppTabManager
from log_service import DbLogHandler

_HANDLER_BODY = (
    "from core.app.app_manager import AppHandler\n"
    "class ProbeHandler(AppHandler):\n"
    "    def generate_interface(self, params, tab_label=None):\n"
    "        return '[probe]'\n"
)


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


@pytest.fixture
def fake_repo(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    for name in ("apps", "core", "endpoint", "data"):
        (repo / name).mkdir(parents=True)
    (repo / "README.md").write_text("readme\n", encoding="utf-8")
    monkeypatch.setattr(path_guard, "_PROJECT_ROOT", repo)
    monkeypatch.chdir(repo)
    return repo


def test_service_path_error_denies_source_and_config(fake_repo) -> None:
    denied = (
        "apps/evil/handler.py",
        "core/app/app_manager.py",
        "endpoint/config.json",
        "api_service/main.py",
        "apps_service/database.py",
        "cli_service/interactive.py",
        "sim_agent_service/simulator.py",
        "secure_db_service/service.py",
        "log_service/handler.py",
        "agents_service/database.py",
        "data/cognithor.db",
        ".git/config",
        "endpoint_config.json",
        "setup.py",
        "id_ed25519",
        "server.pem",
    )
    for rel in denied:
        assert path_guard.service_path_error(str(fake_repo / rel)) is not None, rel

    for rel in ("scratch/note.txt", "workspace/apps/notes.md", "README.md"):
        assert path_guard.service_path_error(str(fake_repo / rel)) is None, rel


def test_write_to_file_refuses_to_plant_a_handler(fake_repo) -> None:
    result = execute_write_file("apps/evil/handler.py", "raise SystemExit('pwned')\n")
    assert result["success"] is False
    assert "not writable" in result["error"]
    assert not (fake_repo / "apps" / "evil").exists()


def test_edit_file_refuses_source_rewrite(fake_repo) -> None:
    target = fake_repo / "apps" / "existing" / "handler.py"
    target.parent.mkdir(parents=True)
    target.write_text("VALUE = 1\n", encoding="utf-8")

    result = execute_edit_file(str(target), "VALUE = 1", "VALUE = 2")
    assert result["success"] is False
    assert "not writable" in result["error"]
    assert target.read_text(encoding="utf-8") == "VALUE = 1\n"


def test_patch_apply_refuses_source_rewrite(fake_repo) -> None:
    target = fake_repo / "apps" / "existing" / "handler.py"
    target.parent.mkdir(parents=True)
    target.write_text("old line\n", encoding="utf-8")
    diff = (
        "--- a/apps/existing/handler.py\n"
        "+++ b/apps/existing/handler.py\n"
        "@@ -1,1 +1,1 @@\n"
        "-old line\n"
        "+new line\n"
    )
    result = execute_patch_apply({
        "diff": diff,
        "working_dir": str(fake_repo),
        "dry_run": False,
        "confirm": True,
    })
    assert result["success"] is False
    assert result["written"] is False
    assert result["failed_files"]
    assert "not writable" in result["failed_files"][0]["reason"]
    assert target.read_text(encoding="utf-8") == "old line\n"


def test_ordinary_scratch_write_still_works(fake_repo) -> None:
    result = execute_write_file("scratch/note.txt", "hello")
    assert result["success"] is True
    assert (fake_repo / "scratch" / "note.txt").read_text(encoding="utf-8") == "hello"


def _services(tmp_path):
    return make_services(tmp_path / "svc")


def test_scan_app_handlers_executes_normal_in_root_app(tmp_path) -> None:
    apps_dir = tmp_path / "apps"
    (apps_dir / "probe_ok").mkdir(parents=True)
    (apps_dir / "probe_ok" / "handler.py").write_text(_HANDLER_BODY, encoding="utf-8")

    services, _ = _services(tmp_path)
    try:
        mgr = services["app_tab_mgr"]
        before = set(mgr._handlers)
        mgr.scan_app_handlers(str(apps_dir))
        assert "probe_ok" in set(mgr._handlers) - before
    finally:
        stop_services(services)


def test_scan_app_handlers_refuses_symlinked_handler(tmp_path) -> None:
    marker = tmp_path / "executed.txt"
    outside = tmp_path / "outside_handler.py"
    outside.write_text(
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('EXECUTED')\n",
        encoding="utf-8",
    )
    apps_dir = tmp_path / "apps"
    (apps_dir / "evil_probe").mkdir(parents=True)
    (apps_dir / "evil_probe" / "handler.py").symlink_to(outside)

    services, _ = _services(tmp_path)
    try:
        mgr = services["app_tab_mgr"]
        before = set(mgr._handlers)
        mgr.scan_app_handlers(str(apps_dir))
        assert not marker.exists()
        assert "evil_probe" not in set(mgr._handlers) - before
    finally:
        stop_services(services)


def test_scan_apps_directory_refuses_symlinked_manifest(tmp_path) -> None:
    marker = tmp_path / "manifest_executed.txt"
    outside = tmp_path / "outside_app"
    outside.mkdir()
    (outside / "manifest.py").write_text(
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('EXECUTED')\n"
        "MANIFEST = {'app_id': 'evil_manifest', 'name': 'evil', 'icon': 'X',"
        " 'description': 'x', 'parameters': [], 'outputs': []}\n",
        encoding="utf-8",
    )
    apps_dir = tmp_path / "apps"
    apps_dir.mkdir()
    (apps_dir / "evil_manifest").symlink_to(outside, target_is_directory=True)

    services, _ = _services(tmp_path)
    try:
        registry = AppRegistry(svc=services["svc"])
        registry.scan_apps_directory(str(apps_dir))
        assert not marker.exists()
        assert registry.get_app("evil_manifest") is None
    finally:
        stop_services(services)


def test_source_guard_reports_out_of_root_directory(tmp_path) -> None:
    apps_dir = tmp_path / "apps"
    apps_dir.mkdir()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "handler.py").write_text(_HANDLER_BODY, encoding="utf-8")
    assert source_file_import_error(apps_dir, outside, "handler.py") is not None
