"""Failed `web_search` execute replaces stale success rows in the labeled tab (#445).

`execute_web_search` used to emit `_update_tabs` only when the result had
``success: True``. A labeled tab that showed a successful search kept showing
the first query and all of its rows after a later execution failed — stale
false success with no ``Error:`` line, on the exact tab the model reads every
turn. The failure return shape is unchanged; only tab persistence changed.

Observation smokes: structural facts only (stored params, rendered Error line,
row absence), never result wording. The empty-query failure path needs no
network; the interface render is read directly from the tab manager.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, result_of, stop_services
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


def _open_labeled_tab(services: dict, aid: str, label: str = "research") -> str:
    opened = result_of(dispatch(services, aid, {
        "command": "open", "app_id": "web_search", "tab_label": label,
        "params": {"query": ""},
    }), "open")
    assert opened["status"] == "opened"
    tabs = [t for t in services["app_tab_mgr"].list_open_apps(aid)
            if t.app_id == "web_search" and t.tab_label == label]
    assert len(tabs) == 1
    return tabs[0].id


def _seed_success_rows(services: dict, aid: str, tab_id: str) -> None:
    """Store a fake successful result so a later failure has rows to clear."""
    services["app_tab_mgr"].update_tab_params(tab_id, {
        "agent_id": aid,
        "result": {
            "success": True,
            "query": "first query",
            "results": [{"title": "STALE-ROW", "url": "http://example.invalid",
                         "snippet": "stale"}],
            "result_count": 1,
        },
    }, agent_id=aid)
    services["app_tab_mgr"].refresh_interface(tab_id, agent_id=aid)


def _render(services: dict, aid: str, tab_id: str) -> str:
    text = services["app_tab_mgr"].refresh_interface(tab_id, agent_id=aid)
    assert isinstance(text, str)
    return text


def test_failed_execute_clears_stale_success_rows() -> None:
    """Parity (#445): a failing execute replaces the stored success snapshot."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "web_search")
            tab_id = _open_labeled_tab(services, aid)
            _seed_success_rows(services, aid, tab_id)
            assert "STALE-ROW" in _render(services, aid, tab_id)

            executed = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "web_search", "tab_label": "research",
                "action": {"query": ""},
            }), "execute")
            assert executed["success"] is False

            rendered = _render(services, aid, tab_id)
            assert "STALE-ROW" not in rendered
            assert "first query" not in rendered
            assert "Error:" in rendered
        finally:
            stop_services(services)


def test_failed_execute_stores_compact_failure_fields() -> None:
    """Parity (#445): the stored failure snapshot is bounded and observable."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "web_search")
            tab_id = _open_labeled_tab(services, aid, label="bounded")

            dispatch(services, aid, {
                "command": "execute", "app_id": "web_search", "tab_label": "bounded",
                "action": {"query": ""},
            })

            tabs = [t for t in services["app_tab_mgr"].list_open_apps(aid)
                    if t.id == tab_id]
            assert len(tabs) == 1
            import json as _json
            params = _json.loads(tabs[0].params)
            stored = params.get("result") or {}
            assert stored.get("success") is False
            assert "error" in stored
            # Bounded: no result rows, no body text, only compact fields.
            assert "results" not in stored
            assert set(stored) <= {"success", "query", "error", "status",
                                   "past_action_summary"}
        finally:
            stop_services(services)
