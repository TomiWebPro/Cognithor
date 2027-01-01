"""Runner <-> simulator parity: a *stored* out-of-range cap is clamped on read.

``config`` refuses out-of-range values, so no test can reach
``clamp_max_past_actions`` (core/agent/command_input.py:295-306) through that
command. An older run or an admin path can still persist such a value on the
agent row, though, and both ``AgentRunner.run`` (runner.py:137/196) and
``simulator._dispatch`` (simulator.py:234) clamp it before rebuilding the world.
Otherwise the ``__past_actions__`` tab params would advertise a budget neither
path actually enforces.

We write the value straight onto the agent row (bypassing the ``config`` gate),
then observe the clamped cap stored in the ``__past_actions__`` tab on each
context path. Only state we set is observed, never rendered wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.command_input import clamp_max_past_actions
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


def _store_cap(services: dict, aid: str, raw) -> None:
    services["svc"].execute(
        "UPDATE agents SET max_past_actions = ? WHERE agent_id = ?",
        (raw, aid),
    )


def _past_actions_cap(services: dict, aid: str):
    mgr = services["app_tab_mgr"]
    tab = next(t for t in mgr.list_open_apps(aid)
               if t.app_id == "__past_actions__")
    return json.loads(tab.params).get("max_past_actions")


@pytest.mark.parametrize("raw, expected", [
    (15000, 10000),  # above MAX_PAST_ACTIONS_CAP (10000)
    (9999, 9999),    # inside the raised cap stays as stored
    (1, 3),       # below MIN_PAST_ACTIONS
    ("bogus", 15),  # non-numeric stored value falls back to the default
])
def test_stored_out_of_range_cap_clamps_on_both_context_paths(raw, expected) -> None:
    """Both context paths advertise the same clamped cap from a bad stored row."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"cap-clamp-{path}").agent_id
                _store_cap(services, aid, raw)
                agent = services["agent_mgr"].get_agent(aid)
                effective = clamp_max_past_actions(agent.max_past_actions or 15)
                if path == "sim":
                    # _dispatch resolves agent flags through the shared clamp.
                    dispatch(services, aid, {"command": "context"})
                else:
                    # AgentRunner.run clamps once before building the context.
                    services["app_tab_mgr"].get_agent_context(
                        aid, max_past_actions=effective)
                observed[path] = (effective, _past_actions_cap(services, aid))
            assert observed["sim"] == observed["run"] == (expected, expected)
        finally:
            stop_services(services)
