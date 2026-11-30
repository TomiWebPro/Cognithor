"""``PUT /agents/{id}`` world flags are REST-only, cause-less tab mutations (#489).

``update_agent`` in ``api_service/routers/agents_router.py`` accepts
``context_window``, ``max_past_actions``,
``agent_can_change_max_past_actions`` and ``show_time`` and forwards them to
``agents_service.database.update_agent``. Those fields are authoritative:
``core/app/app_manager.ensure_persistent_tabs`` turns ``show_time=False`` into a
raw ``DELETE FROM agent_open_apps`` for ``__time__`` and patches the
``__past_actions__`` params for the others. Both dispatch paths re-read the
flags every turn, so the agent-visible world changes materially — yet the route
writes no past-action cause row and neither path exposes a brace command for
``show_time`` / ``context_window`` / ``agent_can_change_max_past_actions``
(``config`` covers only ``max_past_actions``). A human rehearsing in
``python -m cli_service.server -s`` sees a working clock and cannot step through
the moment it was removed.

These are KNOWN BASELINE observation smokes (agent.md rule 1: observe, don't
assert wording): pin the absent cause writer and replayable command, plus one
functional flip whose effect is visible while the cause is not. The frozen
``api_service`` exception is used exactly as in #310/#319/#320/#332/#486 — no
code under it (or under ``core`` / ``sim_agent_service``) is edited, and no
issue Status is flipped. Landing a cause row and a replayable command flips
these pins.
"""

from __future__ import annotations

import inspect
import json
import logging
import tempfile
from pathlib import Path

import pytest

from api_service.routers import agents_router
from app_check import ROOT, dispatch, make_services, stop_services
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


def test_update_agent_accepts_world_flags_without_a_cause_writer_known_baseline() -> None:
    """KNOWN BASELINE (#489): the four flags are persisted, nothing is recorded."""
    src = inspect.getsource(agents_router.update_agent)
    assert "def update_agent" in src
    for token in (
        "context_window",
        "max_past_actions",
        "agent_can_change_max_past_actions",
        "show_time",
    ):
        assert token in src, token
    for token in ("record_action", "past_actions_svc", "record_past_action"):
        assert token not in src, token

    db_src = (Path(ROOT) / "agents_service" / "database.py").read_text(encoding="utf-8")
    assert "def update_agent" in db_src
    assert "COALESCE" in db_src  # the flags become authoritative agent fields


def test_no_replayable_command_sets_the_world_flags_known_baseline() -> None:
    """KNOWN BASELINE (#489): ``config`` ignores the three other flags."""
    sim_src = (Path(ROOT) / "sim_agent_service" / "simulator.py").read_text(encoding="utf-8")
    help_line = next(line for line in sim_src.splitlines() if '"apps": {' in line)
    config_line = next(line for line in sim_src.splitlines() if '"config": {' in line)
    assert "max_past_actions" in config_line
    for token in ("show_time", "context_window", "agent_can_change_max_past_actions"):
        assert token not in config_line, token
    assert "List available apps" in help_line  # the observation label is unchanged

    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            mgr = services["agent_mgr"]
            assert mgr.get_agent(aid).show_time is True
            results = dispatch(services, aid, {
                "command": "config",
                "show_time": False,
                "context_window": 8192,
                "agent_can_change_max_past_actions": True,
            })
            errors = [r for r in results if r.get("type") == "error"]
            assert errors
            assert all("max_past_actions" in json.dumps(r.get("data")) for r in errors)
            assert mgr.get_agent(aid).show_time is True  # world unchanged
        finally:
            stop_services(services)


def test_rest_show_time_flip_deletes_time_tab_with_no_cause_row_known_baseline() -> None:
    """KNOWN BASELINE (#489): effect visible in-world, cause absent from ledger."""
    mgr_src = (Path(ROOT) / "core" / "app" / "app_manager.py").read_text(encoding="utf-8")
    assert "def ensure_persistent_tabs" in mgr_src
    assert "if not show_time:" in mgr_src
    assert '"__time__"' in mgr_src
    assert "DELETE FROM agent_open_apps" in mgr_src
    assert "record_action" not in mgr_src  # the deletion writes no cause line

    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            mgr = services["agent_mgr"]
            past = services["past_actions_svc"]
            # Prime one observation so its own record is not counted as a cause.
            dispatch(services, aid, {"command": "context"})
            before = past.count_actions(aid)

            mgr.update_agent(agent_id=aid, show_time=False)

            assert past.count_actions(aid) == before  # no cause row for the flip
            world = json.dumps(dispatch(services, aid, {"command": "context"}))
            assert "[Time]" not in world  # the clock tab vanished from the world
        finally:
            stop_services(services)
