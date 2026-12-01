"""The simulated clock is a command-less, cause-less global REST mutation (#334).

``PUT /time/config`` (``api_service/routers/time_router.py:29-55``) is the only
writer of the shared ``TimeService``. Its storage table
(``core/time/time_service.py:50-56``) has only ``key, value`` — no ``agent_id`` —
so one call warps every agent's clock. ``set_config`` mutates memory + DB and
nothing else; ``api_service/`` contains zero ``record_action`` calls, so no past
action row explains the jump. Neither ``AgentRunner`` nor ``simulator._dispatch``
accepts a time-setting command: the only ``config`` command handles
``max_past_actions``. The ``__time__`` tab re-renders the new value but never a
cause line, so a human cannot step through "the moment the clock jumped" even
though it fires alarms, changes the diary date and ages notes.

COORDINATION.md:23 freezes ``api_service`` and ``core`` for builders and the
issue's suggested fix lives there, so this file only *observes* the shipped
route/services — no code under those paths is edited. Observation smokes, no
wording snapshots: structural facts (global key/value table, no cause writer,
no dispatch command, no cause line) and one functional flip showing the world
changes while the past-action ledger stays empty. Pinned as a KNOWN BASELINE so
a fix that adds a ``set_time`` command / cause row flips these.
"""

from __future__ import annotations

import inspect
import logging
import tempfile
from pathlib import Path

import pytest

from api_service.routers import time_router
from app_check import ROOT, make_services, stop_services
from core.agent.runner import AgentRunner
from core.time import time_handler
from core.time.time_service import TimeService
from log_service import DbLogHandler
from sim_agent_service import simulator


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


def _py_files(*parts: str) -> list[Path]:
    return sorted((Path(ROOT).joinpath(*parts)).rglob("*.py"))


def test_clock_is_global_rest_only_and_records_no_cause() -> None:
    """FIXED (#334): the REST clock write records one cause row per agent."""
    assert "agent_id" not in inspect.getsource(TimeService._init_db)
    src = inspect.getsource(time_router.set_time_config)
    assert "time_svc.set_config(" in src
    assert "record_global_mutation" in src
    assert "past_actions_svc" in src

    # Still no brace command in either dispatch path: replayability is the
    # documented remainder.
    for parts in (("core", "agent", "runner.py"), ("sim_agent_service", "simulator.py")):
        text = Path(ROOT).joinpath(*parts).read_text(encoding="utf-8")
        for token in ("set_time", "time_config", "real_epoch", "agent_epoch"):
            assert token not in text, (parts, token)

    # No brace command in either dispatch path can set or jump the clock.
    for parts in (("core", "agent", "runner.py"), ("sim_agent_service", "simulator.py")):
        text = Path(ROOT).joinpath(*parts).read_text(encoding="utf-8")
        for token in ("set_time", "time_config", "real_epoch", "agent_epoch"):
            assert token not in text, (parts, token)


def test_only_config_command_handles_max_past_actions() -> None:
    """KNOWN BASELINE (#334): the shared command surface has no clock control."""
    runner_src = inspect.getsource(AgentRunner._handle_commands_in_order)
    assert 'if command == "config":' in runner_src
    assert 'raw_max = cmd_obj.get("max_past_actions")' in runner_src
    assert "set_time" not in runner_src

    sim_src = inspect.getsource(simulator._dispatch)
    assert 'elif command in ("config",):' in sim_src
    assert 'new_max = item.get("max_past_actions")' in sim_src
    assert "set_time" not in sim_src


def test_time_tab_renders_the_value_but_no_cause_line() -> None:
    """KNOWN BASELINE (#334): the rebuilt __time__ tab explains no clock jump."""
    src = inspect.getsource(time_handler.TimeHandler.generate_interface)
    assert 'f"  Now: {time_str}"' in src
    assert 'f"  Agent time: {time_str} ({speed} than human)"' in src
    assert "set_time" not in src
    assert "cause" not in src.lower()


def test_clock_flip_changes_world_with_no_past_action_or_cause() -> None:
    """KNOWN BASELINE (#334): a bare set_config warps the world unreplayably."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()  # freeze the world across the flip
            cols = [r["name"] for r in services["svc"].query(
                "PRAGMA table_info(time_config)"
            )]
            assert cols == ["key", "value"]  # no per-agent scoping

            time_svc = services["time_svc"]
            mgr = services["app_tab_mgr"]
            past_svc = services["past_actions_svc"]
            cfg_before = time_svc.get_config()
            ctx_before = mgr.get_agent_context(agent_id)
            count_before = past_svc.count_actions(agent_id)

            # The REST route's only effect (api_service is frozen): a bare flip.
            cfg_after = time_svc.set_config(
                agent_epoch="2030-01-01T00:00:00", ratio=2.0
            )
            assert cfg_after.ratio == 2.0
            assert cfg_after.agent_epoch != cfg_before.agent_epoch

            ctx_after = mgr.get_agent_context(agent_id)
            assert ctx_after != ctx_before
            assert "2.0x faster than human" in ctx_after
            # The value is visible but the cause never is, and nothing was kept.
            assert past_svc.count_actions(agent_id) == count_before
            for token in ("set_time", "time_config", "2030-01-01", "Cause:"):
                assert token not in ctx_after, token
        finally:
            stop_services(services)
