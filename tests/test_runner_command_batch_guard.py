"""Unit tests for the per-turn command batch guard in AgentRunner."""
from __future__ import annotations

import json
from types import SimpleNamespace

from core.agent.runner import (
    MAX_COMMANDS_PER_TURN,
    MAX_IDENTICAL_COMMANDS_PER_TURN,
    AgentRunner,
    _CommandEffect,
)


def _make_runner():
    recorded: list[dict] = []
    executed: list[dict] = []

    runner = object.__new__(AgentRunner)
    runner.past_actions_svc = None
    runner.time_svc = None
    runner._last_commands_mutated = False
    runner._last_execute_handler_exception = False

    def _record(_agent_id: str, payload: dict) -> None:
        recorded.append(payload)

    def _fake_execute(_self, cmd_obj, _agent, _agent_id, visible_results):
        executed.append(cmd_obj)
        visible_results.append({"command": "execute", "data": {"ok": True}})
        return _CommandEffect()

    runner._record_command_outcome = _record
    runner._COMMAND_HANDLERS = {"execute": _fake_execute}
    return runner, executed, recorded


def _agent():
    return SimpleNamespace(id="a1", show_notes=True, show_diary=True, max_past_actions=128)


def test_interleaved_duplicate_array_is_capped() -> None:
    """Mirrors Q38 runaway turns (e.g. 4 files repeated 117x each in one array)."""
    runner, executed, recorded = _make_runner()
    items = []
    for _ in range(117):
        for name in ("api.log", "auth.log", "db.log", "worker.log"):
            items.append({
                "command": "execute",
                "app_id": "read_from_file",
                "params": {"filePath": name},
            })
    _resp, _wait, visible, _only = runner._handle_commands_in_order(
        json.dumps(items), _agent(), "a1"
    )
    assert len(executed) == 4 * MAX_IDENTICAL_COMMANDS_PER_TURN
    errors = [v["data"] for v in visible if v.get("command") == "error"]
    assert len(errors) == 1
    assert errors[0]["error"] == "command_batch_guard"
    assert errors[0]["dispatched"] == 4 * MAX_IDENTICAL_COMMANDS_PER_TURN
    assert errors[0]["skipped_duplicates"] == 4 * (117 - MAX_IDENTICAL_COMMANDS_PER_TURN)
    assert errors[0]["skipped_over_cap"] == 0
    assert recorded == errors


def test_distinct_oversized_array_hits_turn_cap() -> None:
    runner, executed, recorded = _make_runner()
    total = MAX_COMMANDS_PER_TURN + 15
    items = [
        {"command": "execute", "app_id": "read_from_file", "params": {"filePath": f"f{i}.log"}}
        for i in range(total)
    ]
    _resp, _wait, visible, _only = runner._handle_commands_in_order(
        json.dumps(items), _agent(), "a1"
    )
    assert len(executed) == MAX_COMMANDS_PER_TURN
    errors = [v["data"] for v in visible if v.get("command") == "error"]
    assert len(errors) == 1
    assert errors[0]["error"] == "command_batch_guard"
    assert errors[0]["dispatched"] == MAX_COMMANDS_PER_TURN
    assert errors[0]["skipped_over_cap"] == 15
    assert recorded == errors


def test_concatenated_duplicate_blocks_are_guarded() -> None:
    runner, executed, recorded = _make_runner()
    cmd = json.dumps({"command": "execute", "app_id": "read_from_file", "params": {"filePath": "a.txt"}})
    text = "\n".join([cmd] * 10)
    _resp, _wait, visible, _only = runner._handle_commands_in_order(text, _agent(), "a1")
    assert len(executed) == MAX_IDENTICAL_COMMANDS_PER_TURN
    errors = [v["data"] for v in visible if v.get("command") == "error"]
    assert len(errors) == 1
    assert errors[0]["skipped_duplicates"] == 10 - MAX_IDENTICAL_COMMANDS_PER_TURN
    assert recorded == errors


def test_normal_batch_and_single_recheck_pass_without_guard() -> None:
    """Allows e.g. test -> edit -> test in one turn with zero guard errors."""
    runner, executed, recorded = _make_runner()
    items = [
        {"command": "execute", "app_id": "terminal", "params": {"cmd": "pytest"}},
        {"command": "execute", "app_id": "edit_file", "params": {"filePath": "x.py", "oldString": "a", "newString": "b"}},
        {"command": "execute", "app_id": "terminal", "params": {"cmd": "pytest"}},
    ]
    _resp, _wait, visible, _only = runner._handle_commands_in_order(
        json.dumps(items), _agent(), "a1"
    )
    assert len(executed) == 3
    assert not any(v.get("command") == "error" for v in visible)
    assert recorded == []
