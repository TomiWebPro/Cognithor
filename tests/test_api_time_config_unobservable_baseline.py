"""The simulated clock was a command-less, cause-less global REST mutation (#334).

``PUT /time/config`` (``api_service/routers/time_router.py:29-55``) is the only
REST writer of the shared ``TimeService``. Its storage table
(``core/time/time_service.py:50-56``) has only ``key, value`` — no ``agent_id``
(step 4, per-agent scoping, remains future work). ``set_config`` mutates memory
+ DB and records the applied values in ``TimeService.last_change``; both
dispatch paths accept a ``set_time`` command delegating to it with one bounded
outcome row each, and the ``__time__`` tab renders one canonical
``Last change:`` line — so a human can step through "the moment the clock
jumped" even though it fires alarms, changes the diary date and ages notes.

FIXED pins: the command exists on both paths, the tab names the last change,
and a bare flip still writes no past-action row (the REST cause row comes from
``record_global_mutation`` in the route, api_service is frozen).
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

    # FIXED (#334): replayability landed — both dispatch paths accept a
    # set_time command delegating to the shared TimeService. The table stays
    # global (per-agent clock is explicit future work, step 4).
    from core.agent.command_input import RECOGNIZED_COMMANDS

    assert "set_time" in RECOGNIZED_COMMANDS
    for parts in (("core", "agent", "runner.py"), ("sim_agent_service", "simulator.py")):
        text = Path(ROOT).joinpath(*parts).read_text(encoding="utf-8")
        assert "set_time" in text, parts
        assert "time_svc.set_config(" in text, parts


def test_only_config_command_handles_max_past_actions() -> None:
    """FIXED (#334): the shared command surface includes set_time clock control."""
    runner_src = inspect.getsource(AgentRunner._handle_commands_in_order)
    assert 'if command == "config":' in runner_src
    assert 'raw_max = cmd_obj.get("max_past_actions")' in runner_src
    assert 'elif command == "set_time":' in runner_src

    sim_src = inspect.getsource(simulator._dispatch_inner)
    assert 'elif command in ("config",):' in sim_src
    assert 'new_max = item.get("max_past_actions")' in sim_src
    assert 'elif command in ("set_time",):' in sim_src


def test_time_tab_renders_the_value_but_no_cause_line() -> None:
    """FIXED (#334): the rebuilt __time__ tab names the last clock change."""
    src = inspect.getsource(time_handler.TimeHandler.generate_interface)
    assert 'f"  Now: {time_str}"' in src
    assert 'f"  Agent time: {time_str} ({speed} than human)"' in src
    assert "Last change:" in src


def test_clock_flip_changes_world_with_no_past_action_or_cause() -> None:
    """FIXED (#334): a set_config flip changes the world with a tab cause line."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()  # freeze the world across the flip
            cols = [r["name"] for r in services["svc"].query(
                "PRAGMA table_info(time_config)"
            )]
            assert cols == ["key", "value"]  # no per-agent scoping (step 4)

            time_svc = services["time_svc"]
            mgr = services["app_tab_mgr"]
            past_svc = services["past_actions_svc"]
            assert time_svc.get_last_change() is None  # nothing changed yet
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
            # The bare service write still records no past action row — but
            # the cause is no longer invisible: the tab carries the change.
            assert past_svc.count_actions(agent_id) == count_before
            assert "Last change:" in ctx_after
            assert "2030-01-01" in ctx_after
            assert time_svc.get_last_change()["ratio"] == 2.0
        finally:
            stop_services(services)
