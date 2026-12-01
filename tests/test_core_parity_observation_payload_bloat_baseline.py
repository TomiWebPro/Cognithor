"""Simulator `apps` / `tabs` observations persist their whole payload (#247).

agent.md Testing rule 3 makes the simulator the contract. The `context`
observation was fixed in #087 to record only a compact acknowledgement in
``__past_actions__`` while still returning the full text to the caller. The
`apps` and `tabs` branches still do ``record_action(json.dumps({"apps"/"tabs":
data}))``, so one observation writes the entire catalog/tab list into a single
assistant row that is re-materialized into every later rebuilt context.

These are observation smokes: structural facts only (stored row shape, payload
length, presence of full catalog markers), never rendered wording or ids. The
bloat is pinned as a KNOWN BASELINE so a simulator fix that routes both
branches through ``_record_observation`` can flip the assertions.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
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


def _assistant_rows(services: dict, agent_id: str) -> list[str]:
    return [r.content for r in
            services["past_actions_svc"].get_recent_actions(agent_id, 50)
            if r.role == "assistant"]


def _payload(text: str) -> dict:
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def test_context_observation_already_records_only_a_compact_ack() -> None:
    """Control: the #087 pattern is present for `context` — short, compact ack."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(name="obs-context-compact").agent_id
            dispatch(services, aid, {"command": "context"})

            rows = _assistant_rows(services, aid)
            acks = [p for p in map(_payload, rows) if p.get("command") == "context"]
            assert len(acks) == 1
            assert acks[0]["compact"] is True
            assert "chars" in acks[0] and "lines" in acks[0]
            assert all(len(r) < 200 for r in rows)
        finally:
            stop_services(services)


def test_apps_observation_persists_only_a_compact_ack() -> None:
    """FIXED (#247 + #490): the usable set is returned in-turn; only a compact
    acknowledgement is persisted into ``__past_actions__``."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(name="obs-apps-bloat").agent_id
            install_app(services, aid, "list_directory")
            results = dispatch(services, aid, {"command": "apps"})

            catalog = next(r["data"] for r in results
                           if r.get("type") == "result" and r.get("command") == "apps")
            # Issue #490: the human observes the usable set, not the catalog.
            assert {a["app_id"] for a in catalog} == {"list_directory"}

            rows = _assistant_rows(services, aid)
            acks = [p for p in map(_payload, rows)
                    if p.get("command") == "apps"]
            assert len(acks) == 1
            assert acks[0]["compact"] is True
            assert acks[0]["count"] == len(catalog)
            assert all(len(r) < 500 for r in rows)
            assert not any("apps" in p and isinstance(p.get("apps"), list)
                           for p in map(_payload, rows))
        finally:
            stop_services(services)


def test_tabs_observation_persists_only_a_compact_ack() -> None:
    """FIXED (#247): `tabs` returns the full list in-turn but persists a compact ack."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(name="obs-tabs-bloat").agent_id
            install_app(services, aid, "list_directory")
            dispatch(services, aid, {
                "command": "open", "app_id": "list_directory", "params": {},
            })

            results = dispatch(services, aid, {"command": "tabs"})
            tabs = next(r["data"] for r in results
                        if r.get("type") == "result" and r.get("command") == "tabs")
            assert tabs

            rows = _assistant_rows(services, aid)
            acks = [p for p in map(_payload, rows)
                    if p.get("command") == "tabs"]
            assert len(acks) == 1
            assert acks[0]["compact"] is True
            assert acks[0]["count"] == len(tabs)
            assert not any("tabs" in p and isinstance(p.get("tabs"), list)
                           for p in map(_payload, rows))
        finally:
            stop_services(services)
