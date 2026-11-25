"""core/app/app_manager.py tab ops: the open->execute->close loop, both paths.

The protocol-loop smoke drives that loop through ``_dispatch`` only. Because the
simulator is the contract (agent.md Testing rules #3), the same loop through
production ``AgentRunner._handle_commands_in_order`` must leave the same tab
state and the same bounded result data. This smoke observes exactly those two
things for one real installed app, plus a clean close error path.

Per the file-search baseline, ``open`` is checked for status + app_id only; the
listing is observed solely on the ``execute`` result. Tab ids and interface text
are generated per call, so they are deliberately left out of the comparison.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

APP = "list_directory"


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


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, aid: str, path: str, payload: dict) -> list:
    if path == "sim":
        return dispatch(services, aid, payload)
    agent = services["agent_mgr"].get_agent(aid)
    _, _, visible, _ = _runner(services)._handle_commands_in_order(
        json.dumps(payload), agent, aid)
    return visible


def _data(items: list, command: str) -> dict:
    """First result payload for ``command`` (both wrapper shapes carry data)."""
    for r in items:
        if r.get("command") == command and isinstance(r.get("data"), dict):
            return r["data"]
    raise AssertionError(f"no data for {command!r} in {items}")


def _has_error(items: list) -> bool:
    return any("error" in r.get("data", {}) for r in items
               if isinstance(r.get("data"), dict))


def _ephemeral_tabs(services: dict, aid: str) -> list:
    tabs = [t for t in services["app_tab_mgr"].list_open_apps(aid)
            if not t.is_persistent]
    snapshot = []
    for t in tabs:
        params = json.loads(t.params) if t.params else {}
        snapshot.append((t.app_id, t.tab_label, params.get("path"),
                         sorted(e["name"] for e in (params.get("result") or {})
                                .get("entries", []))))
    return sorted(snapshot)


def test_open_execute_close_leaves_same_tab_state_on_both_paths() -> None:
    """A real app walks the whole loop with identical tab state on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        (work / "alpha.txt").write_text("alpha")
        (work / "beta.log").write_text("beta")

        services, _ = make_services(tmp)
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"tabloop-{path}").agent_id
                install_app(services, aid, APP)

                opened = _data(_drive(services, aid, path, {
                    "command": "open", "app_id": APP,
                    "tab_label": "Listing", "params": {"path": str(work)},
                }), "open")
                after_open = _ephemeral_tabs(services, aid)

                executed = _data(_drive(services, aid, path, {
                    "command": "execute", "app_id": APP,
                    "action": {"path": str(work)}, "tab_label": "Listing",
                }), "execute")
                after_execute = _ephemeral_tabs(services, aid)

                tabs = [t for t in services["app_tab_mgr"].list_open_apps(aid)
                        if not t.is_persistent]
                tab_id = tabs[0].id if tabs else None
                closed = _drive(services, aid, path, {
                    "command": "close", "tab_id": tab_id,
                })
                after_close = _ephemeral_tabs(services, aid)

                observed[path] = {
                    "open": (opened.get("status"), opened.get("app_id")),
                    "after_open": after_open,
                    "execute": (executed.get("success"), executed.get("entry_count"),
                                sorted(e["name"] for e in executed.get("entries", []))),
                    "after_execute": after_execute,
                    "close_error": _has_error(closed),
                    "after_close": after_close,
                }

            assert observed["sim"] == observed["run"]
            run = observed["run"]
            assert run["open"] == ("opened", APP)
            assert len(run["after_open"]) == 1
            assert run["execute"] == (True, 2, ["alpha.txt", "beta.log"])
            assert len(run["after_execute"]) == 1
            assert run["after_execute"][0][3] == ["alpha.txt", "beta.log"]
            assert run["close_error"] is False
            assert run["after_close"] == []
        finally:
            stop_services(services)


def test_close_unknown_tab_is_a_clean_error_on_both_paths() -> None:
    """A close of a missing tab yields an error and mutates nothing, on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"tabclose-err-{path}").agent_id
                install_app(services, aid, APP)
                before = _ephemeral_tabs(services, aid)
                result = _drive(services, aid, path, {
                    "command": "close", "tab_id": "no-such-tab",
                })
                observed[path] = (_has_error(result), before,
                                  _ephemeral_tabs(services, aid))
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] is True
            assert observed["run"][1] == observed["run"][2] == []
        finally:
            stop_services(services)
