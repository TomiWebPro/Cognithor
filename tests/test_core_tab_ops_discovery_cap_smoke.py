"""Tab-op gaps: handler auto-discovery branches and the tab-label cap.

``AppTabManager.scan_app_handlers`` is the automatic discovery entry point
(COORDINATION.md "Discovery is automatic; no core edits ever"), yet sibling
smokes only exercise it indirectly through a healthy real apps dir. This file
drives it against a crafted directory to observe which entries register and
which are skipped, and pins the #242 120-char label cap at the open choke point.

Only registered handler keys, rendered markers and stored tab labels are
observed — no log text or rendered wording is asserted.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import _MAX_TAB_LABEL_CHARS as CAP, _TAB_LABEL_TRUNCATION_SUFFIX as SUFFIX
from log_service import DbLogHandler

_CTX_HANDLER = '''\
from core.app.app_manager import AppHandler

class CtxHandler(AppHandler):
    def __init__(self, context):
        super().__init__(context)
    def generate_interface(self, params, tab_label=None):
        return "[ctx:" + str(self._context is not None) + "]"
'''

_NOARG_HANDLER = '''\
from core.app.app_manager import AppHandler

class NoArgHandler(AppHandler):
    def __init__(self):
        super().__init__()
    def generate_interface(self, params, tab_label=None):
        return "[noarg]"
'''

_SUBCLASSLESS_HANDLER = '''\
VALUE = 1
'''

_BROKEN_HANDLER = '''\
this is not valid python (
'''

_SKIPPED_HANDLER = '''\
from core.app.app_manager import AppHandler

class SkippedHandler(AppHandler):
    def generate_interface(self, params, tab_label=None):
        return "[skipped]"
'''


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


def _write(apps_dir: Path, app_id: str, body: str | None) -> None:
    folder = apps_dir / app_id
    folder.mkdir()
    if body is not None:
        (folder / "handler.py").write_text(body)


def test_scan_app_handlers_registers_both_constructor_forms() -> None:
    """Context-taking and no-arg handlers register; bad entries are skipped."""
    with tempfile.TemporaryDirectory() as tmp:
        apps_dir = Path(tmp) / "apps"
        apps_dir.mkdir()
        _write(apps_dir, "scan_ctx_app", _CTX_HANDLER)
        _write(apps_dir, "scan_noarg_app", _NOARG_HANDLER)
        _write(apps_dir, "scan_no_handler", None)
        _write(apps_dir, "scan_subclassless", _SUBCLASSLESS_HANDLER)
        _write(apps_dir, "scan_broken", _BROKEN_HANDLER)
        _write(apps_dir, "__skip_system", _SKIPPED_HANDLER)
        (apps_dir / "stray.py").write_text("VALUE = 1")

        services, _ = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            before = set(mgr._handlers)
            mgr.scan_app_handlers(str(apps_dir))
            added = set(mgr._handlers) - before

            assert "scan_ctx_app" in added
            assert "scan_noarg_app" in added
            assert not any(name.startswith("scan_") and name not in
                           ("scan_ctx_app", "scan_noarg_app") for name in added)
            assert "__skip_system" not in added
            assert mgr._handlers["scan_ctx_app"].generate_interface({}) == "[ctx:True]"
            assert mgr._handlers["scan_noarg_app"].generate_interface({}) == "[noarg]"
            assert "[ctx:True]" in mgr._generate_interface("scan_ctx_app", {})
        finally:
            stop_services(services)


def test_scan_app_handlers_ignores_non_directory_apps_root() -> None:
    """A missing or file-shaped apps root is a no-op, not an exception."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        apps_dir = tmp / "apps"
        apps_dir.mkdir()
        _write(apps_dir, "scan_single_app", _CTX_HANDLER)
        stray = tmp / "apps_file"
        stray.write_text("not a dir")

        services, _ = make_services(tmp)
        try:
            mgr = services["app_tab_mgr"]
            baseline = dict(mgr._handlers)
            mgr.scan_app_handlers(str(tmp / "does_not_exist"))
            mgr.scan_app_handlers(str(stray))
            assert mgr._handlers.keys() == baseline.keys()
            assert "scan_single_app" not in mgr._handlers
        finally:
            stop_services(services)


@pytest.mark.parametrize("length", [CAP - 1, CAP, CAP + 1, CAP + 80])
def test_open_caps_tab_label_before_persist(length) -> None:
    """The open choke point stores at most CAP label chars (#242)."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "list_directory")
            label = "L" * length
            tab_id, interface = services["app_tab_mgr"].open_app(
                agent_id, "list_directory", tab_label=label, params={},
            )
            stored = services["app_tab_mgr"].get_open_app(tab_id, agent_id).tab_label
            assert len(stored) == min(length, CAP)
            if length > CAP:
                assert stored == "L" * (CAP - len(SUFFIX)) + SUFFIX
            else:
                assert stored == label
            assert stored in interface
        finally:
            stop_services(services)


def test_process_tab_operations_rejects_non_container_specs() -> None:
    """A malformed spec container raises cleanly without opening a tab."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "list_directory")
            mgr = services["app_tab_mgr"]
            before = len(mgr.list_open_apps(agent_id))
            with pytest.raises(TypeError):
                mgr.process_tab_operations({"_open_tabs": 123}, agent_id)
            assert len(mgr.list_open_apps(agent_id)) == before
        finally:
            stop_services(services)
