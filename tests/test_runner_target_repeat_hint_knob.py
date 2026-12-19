"""Research E4g2: soft target-repeat hint timing knob.

The same-target guard (app + target repeated on consecutive turns) hints once
and stalls at target_repeat 5. By default the hint fires at target_repeat 3
(streak 4) - two turns before the stall. The E4g2 sweep moves it earlier via
``COGNITHOR_TARGET_REPEAT_HINT``; unset must reproduce the old behaviour
exactly, and the stall point must not move.

Fully offline: a scripted endpoint replaces ``EndpointManager.chat``.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.agent.runner import AgentRunner
from endpoint.providers import UsageInfo
from log_service import DbLogHandler


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


class _ScriptedEndpoint:
    """Fake provider gateway: one scripted reply per ``chat()`` call."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.prompts: list[str] = []

    def chat(self, messages, **kwargs):
        self.prompts.append(messages[-1].content)
        if not self.responses:
            raise AssertionError("run_loop made an unexpected extra model call")
        return self.responses.pop(0), UsageInfo(
            input_tokens=10, output_tokens=5, cost=0.001, model="fake-model")

    def record_run(self, **kwargs):
        pass


def _runner(services: dict, endpoint) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=endpoint,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services["past_actions_svc"],
        notes_manager=services["notes_manager"],
        diary_svc=services["diary_svc"],
        alarm_svc=services["alarm_svc"],
        agent_app_mgr=services["agent_app_mgr"],
        time_svc=services["time_svc"],
    )


def _refine_script(target: str, executes: int = 6) -> list[str]:
    script = [json.dumps({
        "command": "open", "app_id": "write_to_file",
        "params": {"filePath": target}})]
    script += [
        json.dumps({
            "command": "execute", "app_id": "write_to_file",
            "action": {"filePath": target, "content": "x" * n}})
        for n in range(1, executes + 1)
    ]
    return script


def _loop(monkeypatch, env: dict, script: list[str], max_turns: int = 12):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    with tempfile.TemporaryDirectory() as tmp:
        target = str(Path(tmp) / "note.txt")
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, "write_to_file")
            endpoint = _ScriptedEndpoint([s.replace("__TARGET__", target)
                                          for s in script])
            result = _runner(services, endpoint).run_loop(
                aid, max_turns=max_turns, max_seconds=60)
            return result, endpoint
        finally:
            stop_services(services)


def test_default_hint_fires_two_turns_before_the_stall(monkeypatch) -> None:
    result, endpoint = _loop(monkeypatch, {}, _refine_script("__TARGET__"))
    assert result["status"] == "stalled"
    assert result["stall_reason"] == "target_repeat"
    assert result["target_repeat_streak"] == 6
    assert result["hints"]["repeat"] == 1
    # open(t1) then executes: target_repeat 3 on t5 -> hint lands after t5,
    # so turn 6's prompt is the first to carry it, with the true count.
    assert all("Same app target repeated" not in p for p in endpoint.prompts[:5])
    assert "Same app target repeated 4x" in endpoint.prompts[5]


def test_earlier_hint_at_one_repeat(monkeypatch) -> None:
    result, endpoint = _loop(
        monkeypatch, {"COGNITHOR_TARGET_REPEAT_HINT": "1"},
        _refine_script("__TARGET__"))
    # The stall stays at target_repeat 5; only the hint moves.
    assert result["status"] == "stalled"
    assert result["stall_reason"] == "target_repeat"
    assert result["target_repeat_streak"] == 6
    assert result["hints"]["repeat"] == 1
    # target_repeat 1 on t3 -> hint after t3, first visible in turn 4.
    assert all("Same app target repeated" not in p for p in endpoint.prompts[:3])
    assert "Same app target repeated 2x" in endpoint.prompts[3]


def test_hint_at_four_still_stalls_at_five(monkeypatch) -> None:
    result, endpoint = _loop(
        monkeypatch, {"COGNITHOR_TARGET_REPEAT_HINT": "4"},
        _refine_script("__TARGET__"))
    assert result["status"] == "stalled"
    assert result["stall_reason"] == "target_repeat"
    assert result["target_repeat_streak"] == 6
    # t6 fires target_repeat 4 -> hint lands right before the t7 stall.
    assert "Same app target repeated 5x" in endpoint.prompts[6]


def test_once_knob_limits_the_hint_to_the_first_streak(monkeypatch) -> None:
    # Re-open the same file mid-loop: the command changes, so the target
    # streak breaks and rebuilds. Without the once knob the rebuilt streak
    # hints again; with it the goal gets exactly one nudge.
    script = [
        json.dumps({"command": "open", "app_id": "write_to_file",
                    "params": {"filePath": "__TARGET__"}}),
        json.dumps({"command": "execute", "app_id": "write_to_file",
                    "action": {"filePath": "__TARGET__", "content": "a"}}),
        json.dumps({"command": "execute", "app_id": "write_to_file",
                    "action": {"filePath": "__TARGET__", "content": "b"}}),
        json.dumps({"command": "open", "app_id": "write_to_file",
                    "params": {"filePath": "__TARGET__"}}),
        json.dumps({"command": "execute", "app_id": "write_to_file",
                    "action": {"filePath": "__TARGET__", "content": "c"}}),
        json.dumps({"command": "execute", "app_id": "write_to_file",
                    "action": {"filePath": "__TARGET__", "content": "d"}}),
    ]
    result, _ = _loop(monkeypatch, {"COGNITHOR_TARGET_REPEAT_HINT": "1"},
                      script, max_turns=6)
    assert result["hints"]["repeat"] == 2

    result, _ = _loop(
        monkeypatch,
        {"COGNITHOR_TARGET_REPEAT_HINT": "1",
         "COGNITHOR_TARGET_REPEAT_HINT_ONCE": "1"},
        script, max_turns=6)
    assert result["hints"]["repeat"] == 1


def test_knob_is_clamped_and_invalid_falls_back(monkeypatch) -> None:
    result, endpoint = _loop(
        monkeypatch, {"COGNITHOR_TARGET_REPEAT_HINT": "0"},
        _refine_script("__TARGET__"))
    assert result["hints"]["repeat"] == 1
    assert "Same app target repeated 2x" in endpoint.prompts[3]

    result, endpoint = _loop(
        monkeypatch, {"COGNITHOR_TARGET_REPEAT_HINT": "not-a-number"},
        _refine_script("__TARGET__"))
    assert "Same app target repeated 4x" in endpoint.prompts[5]
