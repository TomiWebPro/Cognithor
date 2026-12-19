"""Research E17: wrap-up (T-2) hint wording knob.

The loop emits one close-out hint when two turns remain. E17 A/Bs its wording
per server process via ``COGNITHOR_WRAP_UP_HINT``: "generic" (default, the old
constant byte for byte) vs "explicit" (stop reading; write the deliverable).
Unset must reproduce the old behaviour exactly, and the hint must fire once at
the same turn.

Fully offline: a scripted endpoint replaces ``EndpointManager.chat``.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.agent.runner import (
    AgentRunner,
    _WRAP_UP_HINT_EXPLICIT,
    _WRAP_UP_HINT_GENERIC,
    _wrap_up_hint_text,
)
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


def _varying_script(base, turns: int = 5) -> list[str]:
    # One open+execute pair per turn on a DIFFERENT file, so no repeat guard
    # fires and the run only ends at max_turns.
    script: list[str] = []
    for i in range(turns):
        target = str(base / f"note-{i}.txt")
        script.append(json.dumps({
            "command": "open", "app_id": "write_to_file",
            "params": {"filePath": target}}))
        script.append(json.dumps({
            "command": "execute", "app_id": "write_to_file",
            "action": {"filePath": target, "content": "x" * (i + 1)}}))
    return script


def _loop(monkeypatch, env: dict, max_turns: int = 5):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, "write_to_file")
            endpoint = _ScriptedEndpoint(_varying_script(Path(tmp), max_turns))
            result = _runner(services, endpoint).run_loop(
                aid, max_turns=max_turns, max_seconds=60)
            return result, endpoint
        finally:
            stop_services(services)


def test_default_is_the_old_generic_text(monkeypatch) -> None:
    monkeypatch.delenv("COGNITHOR_WRAP_UP_HINT", raising=False)
    assert _wrap_up_hint_text() == _WRAP_UP_HINT_GENERIC
    result, endpoint = _loop(monkeypatch, {})
    assert result["status"] == "max_turns"
    assert result["hints"]["wrap_up"] == 1
    # Hint fires after turn 3 of 5 -> first visible in turn 4's prompt.
    assert all(_WRAP_UP_HINT_GENERIC not in p for p in endpoint.prompts[:3])
    assert _WRAP_UP_HINT_GENERIC in endpoint.prompts[3]
    assert _WRAP_UP_HINT_EXPLICIT not in endpoint.prompts[3]


def test_explicit_wording_replaces_the_hint(monkeypatch) -> None:
    result, endpoint = _loop(monkeypatch, {"COGNITHOR_WRAP_UP_HINT": "explicit"})
    assert result["status"] == "max_turns"
    assert result["hints"]["wrap_up"] == 1
    assert all(_WRAP_UP_HINT_EXPLICIT not in p for p in endpoint.prompts[:3])
    assert _WRAP_UP_HINT_EXPLICIT in endpoint.prompts[3]
    assert _WRAP_UP_HINT_GENERIC not in endpoint.prompts[3]


def test_unknown_value_falls_back_to_generic(monkeypatch) -> None:
    monkeypatch.setenv("COGNITHOR_WRAP_UP_HINT", "not-a-mode")
    assert _wrap_up_hint_text() == _WRAP_UP_HINT_GENERIC
    result, endpoint = _loop(monkeypatch, {"COGNITHOR_WRAP_UP_HINT": "not-a-mode"})
    assert result["hints"]["wrap_up"] == 1
    assert _WRAP_UP_HINT_GENERIC in endpoint.prompts[3]


def test_hint_fires_once_even_when_it_stays_short(monkeypatch) -> None:
    # max_turns 4: hint after turn 2, turns 3-4 still act -> exactly one hint.
    result, endpoint = _loop(monkeypatch, {}, max_turns=4)
    assert result["hints"]["wrap_up"] == 1
    assert _WRAP_UP_HINT_GENERIC in endpoint.prompts[2]


def test_turns_left_knob_moves_the_hint(monkeypatch) -> None:
    # E17b: offset 4 at max_turns 6 -> hint after turn 2, visible in prompt 3.
    result, endpoint = _loop(
        monkeypatch, {"COGNITHOR_WRAP_UP_TURNS_LEFT": "4"}, max_turns=6)
    assert result["hints"]["wrap_up"] == 1
    assert all("turns left" not in p for p in endpoint.prompts[:2])
    assert "4 turns left" in endpoint.prompts[2]
    assert "if the goal is done" in endpoint.prompts[2]


def test_turns_left_default_and_fallback_are_two(monkeypatch) -> None:
    from core.agent.runner import _wrap_up_turns_left
    monkeypatch.delenv("COGNITHOR_WRAP_UP_TURNS_LEFT", raising=False)
    assert _wrap_up_turns_left() == 2
    monkeypatch.setenv("COGNITHOR_WRAP_UP_TURNS_LEFT", "soon")
    assert _wrap_up_turns_left() == 2
    monkeypatch.setenv("COGNITHOR_WRAP_UP_TURNS_LEFT", "0")
    assert _wrap_up_turns_left() == 1
