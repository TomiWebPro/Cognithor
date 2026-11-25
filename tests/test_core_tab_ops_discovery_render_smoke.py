"""AppTabManager tab ops: discovery skip + rendered open→execute transition.

One smoke per app (agent.md Testing rules): the file_search manifest is valid,
one real open + execute flows through ``tests/app_check.py`` dispatch, and a
clean error path is observed. On top of that loop this file pins two tab-op
branches sibling smokes only describe in comments:

* the rendered interface is a pending hint after ``open`` and shows matches
  only after ``execute`` (the known file_search baseline);
* ``scan_app_handlers`` skips a handler whose constructor raises instead of
  aborting discovery of the other apps in the directory.

Observations are result state, rendered presence/absence of match names and
registered handler keys — never the exact wording of a rendered interface.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import (
    check_manifest,
    dispatch,
    install_app,
    make_services,
    result_of,
    stop_services,
)
from log_service import DbLogHandler

APP = "file_search"

_OK_HANDLER = '''\
from core.app.app_manager import AppHandler

class OkHandler(AppHandler):
    def generate_interface(self, params, tab_label=None):
        return "[ok-handler]"
'''

_CTOR_BOOM_HANDLER = '''\
from core.app.app_manager import AppHandler

class CtorBoomHandler(AppHandler):
    def __init__(self, context):
        raise RuntimeError("constructor exploded")
'''

_MATCHES = ("alpha.py", "gamma.py")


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


def _work_dir(tmp: Path) -> Path:
    work = tmp / "work"
    work.mkdir()
    (work / "alpha.py").write_text("print('hi')")
    (work / "beta.txt").write_text("plain text")
    (work / "sub").mkdir()
    (work / "sub" / "gamma.py").write_text("x = 1")
    return work


def test_manifest_valid() -> None:
    assert check_manifest(APP) == []


def test_rendered_interface_pending_then_executed() -> None:
    """The tab's rendered world changes from pending to matches on execute."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = _work_dir(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)
            mgr = services["app_tab_mgr"]

            # open: assert only status + app_id (known baseline); matches show
            # up on neither the result nor the rendered interface yet.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": APP,
                "tab_label": "search",
                "params": {"query": "*.py", "path": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP
            assert "match_count" not in opened
            assert "matches" not in opened
            tab_id = opened["tab_id"]

            pending = mgr.refresh_interface(tab_id, agent_id=agent_id) or ""
            assert pending
            assert not any(name in pending for name in _MATCHES)

            # execute: matches appear only on this result, never on open.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "tab_label": "search",
                "action": {"query": "*.py", "path": str(work)},
            }), "execute")
            assert executed["success"] is True
            assert executed["match_count"] == 2
            assert sorted(m["name"] for m in executed["matches"]) == list(_MATCHES)

            # The same tab's rendered interface now carries the matches.
            rendered = mgr.refresh_interface(tab_id, agent_id=agent_id) or ""
            assert all(name in rendered for name in _MATCHES)

            # close removes exactly this ephemeral tab.
            closed = result_of(dispatch(services, agent_id, {
                "command": "close", "tab_id": tab_id,
            }), "close")
            assert closed["tab_id"] == tab_id
            assert all(t.id != tab_id for t in mgr.list_open_apps(agent_id))
        finally:
            stop_services(services)


def test_clean_missing_query_error() -> None:
    """A required-param omission fails cleanly through the dispatch path."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": {"path": str(tmp)},
            }), "execute")
            assert executed["success"] is False
            assert isinstance(executed.get("error"), str) and executed["error"]
            assert "matches" not in executed
        finally:
            stop_services(services)


def test_scan_app_handlers_skips_constructor_raising_handler() -> None:
    """A handler that raises in __init__ is skipped; its neighbours still load."""
    with tempfile.TemporaryDirectory() as tmp:
        apps_dir = Path(tmp) / "apps"
        for app_id, body in (
            ("scan_ok_app", _OK_HANDLER),
            ("scan_ctor_boom_app", _CTOR_BOOM_HANDLER),
        ):
            folder = apps_dir / app_id
            folder.mkdir(parents=True)
            (folder / "handler.py").write_text(body)

        services, _ = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            before = set(mgr._handlers)
            mgr.scan_app_handlers(str(apps_dir))
            added = set(mgr._handlers) - before

            assert "scan_ok_app" in added
            assert "scan_ctor_boom_app" not in added
            assert mgr._handlers["scan_ok_app"].generate_interface({}) == "[ok-handler]"
        finally:
            stop_services(services)
