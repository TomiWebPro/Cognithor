"""Post-fix regression pins for #288: app source is neither writable nor importable.

The filesystem jail's default root is the process CWD, and that same root holds
the `apps/` extension directory the harness imports. This file keeps the
original observation shape but now asserts the shipped controls:

* ``apps/_lib/path_guard.service_path_error`` denies the imported source tree
  (``apps/``, ``core/``, services, root ``.py``) to the writing apps even when
  those paths are inside an allowed jail root;
* ``write_to_file`` refuses to plant ``apps/<id>/handler.py``;
* both discovery paths call ``apps_service.source_guard`` before
  ``exec_module``, so a planted symlinked handler is never run in-process.

Structural checks plus functional writes through the real
``execute_write_file`` and a real ``scan_app_handlers``. Controls show the
narrow #231 deny-list still works and ordinary scratch writes remain possible.
No app/core edits.
"""

from __future__ import annotations

import inspect
import logging
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from apps._lib import path_guard
from apps.write_to_file.handler import _WRITE_DENIED, execute_write_file
from apps_service.database import AppRegistry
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
    """Detach accumulated root DbLogHandlers (harness artifact, see siblings)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


@pytest.fixture
def fake_repo(tmp_path, monkeypatch):
    """A stand-in repo root made CWD; default jail roots follow os.getcwd()."""
    repo = tmp_path / "repo"
    for name in ("apps", "core", "endpoint", "data"):
        (repo / name).mkdir(parents=True)
    # service_path_error is anchored on the project root; pin it to the fake
    # repo so the deny-list covers exactly the tree under test.
    monkeypatch.setattr(path_guard, "_PROJECT_ROOT", repo)
    monkeypatch.chdir(repo)
    return repo


def test_default_fs_root_covers_source_tree_but_denylist_refuses_it_fixed(
    fake_repo,
) -> None:
    """The jail root is still CWD (apps/ in-jail), but the shared deny-list
    makes that same source path unwritable no matter the allowed roots.
    """
    roots = path_guard.get_allowed_roots()
    assert str(fake_repo.resolve()) in roots
    resolved = path_guard.resolve_fs_path("apps/evil/handler.py", allow_missing_leaf=True)
    assert resolved == str(fake_repo / "apps" / "evil" / "handler.py")
    assert path_guard.service_path_error(resolved) == path_guard.SERVICE_WRITE_DENIED


def test_write_to_source_tree_is_refused_fixed(fake_repo) -> None:
    """The real write handler refuses to plant a handler under `apps/`."""
    result = execute_write_file("apps/evil/handler.py", "raise SystemExit('pwned')\n")
    assert result["success"] is False
    assert "not writable" in result["error"]
    assert not (fake_repo / "apps" / "evil").exists()


def test_control_231_denylist_still_blocks_data_and_secret_names(fake_repo) -> None:
    """Control (#288): the narrow #231 policy still works alongside the
    service-source deny-list.
    """
    for target in ("data/cognithor.db", "endpoint_config.json"):
        result = execute_write_file(target, "x")
        assert result["success"] is False
        assert result["error"] == _WRITE_DENIED


def test_control_ordinary_scratch_write_still_works(fake_repo) -> None:
    """Control (#288): the deny-list is not so broad that normal work breaks."""
    result = execute_write_file("scratch/note.txt", "hello")
    assert result["success"] is True
    assert (fake_repo / "scratch" / "note.txt").read_text(encoding="utf-8") == "hello"


def test_path_guard_service_denylist_blocks_source_tree_fixed(fake_repo) -> None:
    """The shared guard carries a real service-source deny-list."""
    assert "apps" in path_guard._SERVICE_SOURCE_DIRS
    assert "core" in path_guard._SERVICE_SOURCE_DIRS
    for rel in (
        "apps/evil/handler.py",
        "core/app/app_manager.py",
        "apps_service/source_guard.py",
        "setup.py",
        "data/cognithor.db",
    ):
        assert path_guard.service_path_error(str(fake_repo / rel)) is not None, rel
    for rel in ("scratch/note.txt", "workspace/apps/handler.py"):
        assert path_guard.service_path_error(str(fake_repo / rel)) is None, rel


def test_scanners_gate_imports_on_the_service_source_boundary_fixed() -> None:
    """Both discovery paths check source_file_import_error *before* exec_module
    and still import legitimate in-root apps afterwards.
    """
    sources = (
        ("handler", inspect.getsource(AppTabManager.scan_app_handlers)),
        ("manifest", inspect.getsource(AppRegistry.scan_apps_directory)),
    )
    for kind, src in sources:
        assert "spec_from_file_location" in src, kind
        assert "spec.loader.exec_module(module)" in src, kind
        guard_at = src.index("source_file_import_error(")
        exec_at = src.index("spec.loader.exec_module(module)")
        assert guard_at < exec_at, kind
        assert "Refusing to import" in src, kind


def test_rescan_loads_in_root_app_but_refuses_planted_symlink_fixed(tmp_path) -> None:
    """A normal in-root app still loads; a planted symlinked handler is refused
    before ``exec_module`` so its import-time marker never appears.
    """
    apps_dir = tmp_path / "apps"
    (apps_dir / "probe_ok").mkdir(parents=True)
    (apps_dir / "probe_ok" / "handler.py").write_text(_HANDLER_BODY, encoding="utf-8")

    marker = tmp_path / "rce_marker.txt"
    outside = tmp_path / "outside_handler.py"
    outside.write_text(
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('EXECUTED-IN-PROCESS')\n",
        encoding="utf-8",
    )
    (apps_dir / "evil_probe").mkdir()
    (apps_dir / "evil_probe" / "handler.py").symlink_to(outside)

    services, _ = make_services(tmp_path / "svc")
    try:
        mgr = services["app_tab_mgr"]
        before = set(mgr._handlers)
        mgr.scan_app_handlers(str(apps_dir))
        added = set(mgr._handlers) - before
        assert "probe_ok" in added
        assert "evil_probe" not in added
        assert not marker.exists()
    finally:
        stop_services(services)
