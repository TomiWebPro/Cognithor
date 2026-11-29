"""Agent-writable `apps/` source tree + rescan = in-process code execution (#288).

The FS jail's default root is the process CWD, and that same root holds the
`apps/` extension directory the harness imports. The #231 deny-list in
``write_to_file`` covers ``data/``, ``.git/`` and secret file names but NOT
``apps/**`` or root-level ``.py`` files, so a model can plant
``apps/evil/handler.py``. Both ``AppTabManager.scan_app_handlers`` and
``AppRegistry.scan_apps_directory`` then call ``spec.loader.exec_module`` on
every file under `apps/` with no trusted-root check, running the planted module
inside the service process.

Observation smokes: structural source checks plus functional writes through the
real ``execute_write_file``, and a real ``scan_app_handlers`` over a temp apps
dir carrying an import-time side effect. Pinned as KNOWN BASELINE so a fix
flips these; controls show the narrow #231 deny-list still works and ordinary
scratch writes remain possible. No app/core edits.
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
    monkeypatch.chdir(repo)
    return repo


def test_default_fs_root_is_cwd_so_the_source_tree_is_in_jail_known_baseline(
    fake_repo,
) -> None:
    """KNOWN BASELINE (#288): with no per-agent roots, the jail root is CWD —
    which is exactly where `apps/` lives when the service runs from repo root.
    """
    roots = path_guard.get_allowed_roots()
    assert str(fake_repo.resolve()) in roots
    resolved = path_guard.resolve_fs_path("apps/evil/handler.py", allow_missing_leaf=True)
    assert resolved == str(fake_repo / "apps" / "evil" / "handler.py")


def test_write_to_source_tree_succeeds_known_baseline(fake_repo) -> None:
    """KNOWN BASELINE (#288): the real write handler plants a handler.py under
    `apps/` with no confirmation gate and no source-path denial.
    """
    result = execute_write_file("apps/evil/handler.py", "raise SystemExit('pwned')\n")
    assert result["success"] is True
    planted = fake_repo / "apps" / "evil" / "handler.py"
    assert planted.exists()
    assert "pwned" in planted.read_text(encoding="utf-8")


def test_control_231_denylist_still_blocks_data_and_secret_names(fake_repo) -> None:
    """Control (#288): the narrow #231 policy exists — it just omits `apps/**`
    and root-level `.py` files, which is what makes the RCE path open.
    """
    for target in ("data/cognithor.db", "endpoint_config.json"):
        result = execute_write_file(target, "x")
        assert result["success"] is False
        assert result["error"] == _WRITE_DENIED


def test_control_ordinary_scratch_write_still_works(fake_repo) -> None:
    """Control (#288): the jail is not so strict that normal work breaks — a
    fix must preserve scratch writes while refusing source-tree writes.
    """
    result = execute_write_file("scratch/note.txt", "hello")
    assert result["success"] is True
    assert (fake_repo / "scratch" / "note.txt").read_text(encoding="utf-8") == "hello"


def test_path_guard_has_no_service_source_denylist_known_baseline() -> None:
    """KNOWN BASELINE (#288): the shared guard only checks containment against
    allowed roots; there is no service-owned source-path deny-list for it to
    enforce.
    """
    src = inspect.getsource(path_guard).lower()
    for marker in ("denied_dirs", "service source", "apps/**", "trusted root"):
        assert marker not in src


def test_scanners_exec_module_every_app_file_without_trusted_root_check_known_baseline() -> None:
    """KNOWN BASELINE (#288): both auto-discovery paths exec_module every file
    found under `apps/` with no realpath/trusted-root gate before the import.
    """
    sources = (
        inspect.getsource(AppTabManager.scan_app_handlers),
        inspect.getsource(AppRegistry.scan_apps_directory),
    )
    for src in sources:
        assert "spec_from_file_location" in src
        assert "spec.loader.exec_module(module)" in src
        lowered = src.lower()
        for marker in ("trusted", "deny", "realpath", "is_relative_to"):
            assert marker not in lowered


def test_rescan_executes_planted_handler_module_known_baseline(tmp_path) -> None:
    """KNOWN BASELINE (#288): drive the real ``scan_app_handlers`` over a temp
    apps dir whose handler.py writes a marker at module import time — the
    marker appears, proving arbitrary module-level code runs in-process.
    """
    apps_dir = tmp_path / "apps"
    apps_dir.mkdir()
    marker = tmp_path / "rce_marker.txt"
    planted = apps_dir / "evil_probe_288"
    planted.mkdir()
    (planted / "handler.py").write_text(
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('EXECUTED-IN-PROCESS')\n",
        encoding="utf-8",
    )

    services, _ = make_services(tmp_path / "svc")
    try:
        mgr = services["app_tab_mgr"]
        assert not marker.exists()
        mgr.scan_app_handlers(str(apps_dir))
        assert marker.read_text(encoding="utf-8") == "EXECUTED-IN-PROCESS"
    finally:
        stop_services(services)
