"""Research E16d: repair-hint cap knob (``COGNITHOR_MAX_PROTOCOL_REPAIRS``).

The DSML-ending E5 runs exhaust the 2-repair cap and are then declared
``completed``; the sweep sets the cap per server process. Defaults must
reproduce today's behaviour exactly. Fully offline: a scripted endpoint
replaces ``EndpointManager.chat``.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.agent.runner import AgentRunner
from endpoint.providers import UsageInfo
from log_service import DbLogHandler

# Matches the unexecuted-tool-call detector but carries no dispatchable JSON
# command, so the turn produces zero command results.
_BLOB = '<tool_call name="read_from_file">please read the notes file</tool_call>'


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


def test_default_caps_repairs_at_two(monkeypatch) -> None:
    # 3 blobs: two are repaired, the third has no repair left -> completed.
    result, endpoint = _loop(monkeypatch, {}, [_BLOB] * 3)
    assert result["status"] == "completed"
    assert result["hints"]["protocol_repair"] == 2
    assert result["turn_count"] == 3
    assert len(endpoint.prompts) == 3


def test_raised_cap_allows_more_repairs(monkeypatch) -> None:
    result, endpoint = _loop(
        monkeypatch, {"COGNITHOR_MAX_PROTOCOL_REPAIRS": "4"}, [_BLOB] * 3 + ["All done."])
    assert result["status"] == "completed"
    assert result["hints"]["protocol_repair"] == 3
    assert result["turn_count"] == 4
    assert "Invalid tool-call format" in endpoint.prompts[-1]


def test_zero_cap_disables_repairs(monkeypatch) -> None:
    result, endpoint = _loop(
        monkeypatch, {"COGNITHOR_MAX_PROTOCOL_REPAIRS": "0"}, [_BLOB] * 2)
    assert result["status"] == "completed"
    assert result["hints"]["protocol_repair"] == 0
    assert result["turn_count"] == 1
    assert len(endpoint.prompts) == 1


def test_invalid_value_falls_back_to_default(monkeypatch) -> None:
    result, _ = _loop(
        monkeypatch, {"COGNITHOR_MAX_PROTOCOL_REPAIRS": "lots"}, [_BLOB] * 3)
    assert result["hints"]["protocol_repair"] == 2
