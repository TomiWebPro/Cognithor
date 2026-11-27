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


def test_apps_observation_persists_the_full_catalog() -> None:
    """KNOWN BASELINE (#247): the returned catalog is also stored verbatim.

    A fix should keep the full ``data`` in the returned result but replace the
    stored assistant row with a compact ``{"command": "apps", "count": N,
    "compact": true}`` acknowledgement; flip this assertion then.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(name="obs-apps-bloat").agent_id
            results = dispatch(services, aid, {"command": "apps"})

            catalog = next(r["data"] for r in results
                           if r.get("type") == "result" and r.get("command") == "apps")
            assert len(catalog) > 50  # the human still observes the whole catalog

            rows = _assistant_rows(services, aid)
            stored = [p["apps"] for p in map(_payload, rows) if "apps" in p]
            assert len(stored) == 1
            assert len(stored[0]) == len(catalog)
            assert any("read_from_file" == a.get("app_id") for a in stored[0])
            assert len(rows[0]) > 1000  # one catalog row, not a compact ack
            assert not any(p.get("compact") is True
                           for p in map(_payload, rows) if "apps" in p)
        finally:
            stop_services(services)


def test_tabs_observation_persists_the_full_tab_list() -> None:
    """KNOWN BASELINE (#247): `tabs` has the same uncompact persistence."""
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
            stored = [p["tabs"] for p in map(_payload, rows) if "tabs" in p]
            assert len(stored) == 1
            assert len(stored[0]) == len(tabs)
            assert all("tab_id" in t and "app_id" in t for t in stored[0])
            assert not any(p.get("compact") is True
                           for p in map(_payload, rows) if "tabs" in p)
        finally:
            stop_services(services)
