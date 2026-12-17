"""Research E11c: exact-repeat guard knobs (threshold + opt-in pre-stall hint).

Defaults must reproduce today's behaviour exactly - stall after three identical
turns and no hint - while the sweep sets ``COGNITHOR_EXACT_REPEAT_STALL`` and
``COGNITHOR_EXACT_REPEAT_HINT`` per server process. Fully offline: a scripted
endpoint replaces ``EndpointManager.chat``.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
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
        self.tracker = self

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


def _loop(monkeypatch, env: dict, script: list[str], max_turns: int = 8):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            endpoint = _ScriptedEndpoint(script)
            result = _runner(services, endpoint).run_loop(
                aid, max_turns=max_turns, max_seconds=60)
            return result, endpoint
        finally:
            stop_services(services)


def _help(n: int) -> list[str]:
    command = json.dumps({"command": "help"})
    return [command] * n


def test_default_still_stalls_after_three_identical_turns(monkeypatch) -> None:
    result, endpoint = _loop(monkeypatch, {}, _help(4))
    assert result["status"] == "stalled"
    assert result["stall_reason"] == "exact_repeat"
    assert result["turn_count"] == 3
    assert result["repeat_streak"] == 3
    assert result["hints"] == {"protocol_repair": 0, "wrap_up": 0, "repeat": 0}
    assert len(endpoint.prompts) == 3


def test_threshold_four_lets_the_fourth_identical_turn_run(monkeypatch) -> None:
    result, endpoint = _loop(
        monkeypatch, {"COGNITHOR_EXACT_REPEAT_STALL": "4"}, _help(5))
    assert result["status"] == "stalled"
    assert result["stall_reason"] == "exact_repeat"
    assert result["turn_count"] == 4
    assert result["repeat_streak"] == 4
    assert len(endpoint.prompts) == 4


def test_threshold_five_needs_five_identical_turns(monkeypatch) -> None:
    # Four identical turns then a final answer: not a stall at threshold 5.
    script = _help(4) + ["All done."]
    result, _ = _loop(monkeypatch, {"COGNITHOR_EXACT_REPEAT_STALL": "5"}, script)
    assert result["status"] == "completed"
    assert result["stall_reason"] is None
    assert result["turn_count"] == 5

    result, _ = _loop(
        monkeypatch, {"COGNITHOR_EXACT_REPEAT_STALL": "5"}, _help(6))
    assert result["status"] == "stalled"
    assert result["stall_reason"] == "exact_repeat"
    assert result["turn_count"] == 5
    assert result["repeat_streak"] == 5


def test_pre_stall_hint_fires_one_turn_before_the_stall(monkeypatch) -> None:
    result, endpoint = _loop(
        monkeypatch, {"COGNITHOR_EXACT_REPEAT_HINT": "1"}, _help(4))
    assert result["status"] == "stalled"
    assert result["turn_count"] == 3
    assert result["hints"]["repeat"] == 1
    # The hint row is recorded after turn 2, so turn 3's prompt carries it.
    assert "Same commands repeated" not in endpoint.prompts[1]
    assert "Same commands repeated" in endpoint.prompts[2]


def test_pre_stall_hint_respects_a_raised_threshold(monkeypatch) -> None:
    result, endpoint = _loop(
        monkeypatch,
        {"COGNITHOR_EXACT_REPEAT_HINT": "1", "COGNITHOR_EXACT_REPEAT_STALL": "5"},
        _help(6),
    )
    assert result["status"] == "stalled"
    assert result["turn_count"] == 5
    # The static `help` target also trips the soft target hint at turn 4, so
    # count occurrences of THIS hint text instead of the shared counter.
    assert "Same commands repeated" not in endpoint.prompts[3]
    assert endpoint.prompts[4].count("Same commands repeated") == 1


def test_hint_off_by_default(monkeypatch) -> None:
    result, endpoint = _loop(monkeypatch, {}, _help(4))
    assert result["hints"]["repeat"] == 0
    assert all("Same commands repeated" not in p for p in endpoint.prompts)
