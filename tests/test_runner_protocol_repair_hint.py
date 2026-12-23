"""Research E16e: repair-hint content knob (``COGNITHOR_REPAIR_HINT``).

The DSML-ending E5 runs re-emit the dialect even after a repair; E16d showed
the cap is not the mechanism. This knob A/Bs the hint text per server process:
"generic" (default) is the old constant byte for byte, "concrete" quotes the
model's own unexecuted blob back (bounded) with a corrected JSON example.
Fully offline: a scripted endpoint replaces ``EndpointManager.chat``.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.agent.runner import AgentRunner, _PROTOCOL_REPAIR_HINT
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


def test_default_hint_is_the_generic_constant(monkeypatch) -> None:
    result, endpoint = _loop(monkeypatch, {}, [_BLOB, "All done."])
    assert result["hints"]["protocol_repair"] == 1
    assert _PROTOCOL_REPAIR_HINT in endpoint.prompts[-1]
    assert "you wrote" not in endpoint.prompts[-1].lower()


def test_concrete_hint_quotes_the_blob_and_example(monkeypatch) -> None:
    result, endpoint = _loop(
        monkeypatch, {"COGNITHOR_REPAIR_HINT": "concrete"}, [_BLOB, "All done."])
    assert result["hints"]["protocol_repair"] == 1
    prompt = endpoint.prompts[-1]
    assert 'name="read_from_file"' in prompt
    assert '{"command":"execute","app_id":"edit_file"' in prompt


def test_concrete_hint_bounds_and_collapses_the_blob(monkeypatch) -> None:
    long_blob = "<tool_call>\n" + ("x" * 900) + "\n</tool_call>"
    _, endpoint = _loop(
        monkeypatch, {"COGNITHOR_REPAIR_HINT": "concrete"}, [long_blob, "All done."])
    prompt = endpoint.prompts[-1]
    hint_line = next(
        line for line in prompt.splitlines() if "Invalid tool-call format" in line)
    expected = " ".join(long_blob.split())[:400]
    assert expected in hint_line
    assert expected + "x" not in hint_line  # nothing beyond the 400-char bound
    assert "\n</tool_call>" not in hint_line  # whitespace collapsed to one line


def test_unknown_value_falls_back_to_generic(monkeypatch) -> None:
    result, endpoint = _loop(
        monkeypatch, {"COGNITHOR_REPAIR_HINT": "loud"}, [_BLOB, "All done."])
    assert result["hints"]["protocol_repair"] == 1
    assert _PROTOCOL_REPAIR_HINT in endpoint.prompts[-1]


# Q05 2026-12-23: bare XML app calls without an app_id= attribute were not
# detected, so the run was declared completed with no work done.
@pytest.mark.parametrize("blob", [
    '<open_app id="text_diff" />',
    '<list_directory path="/tmp/x"/>',
    '<read_from_file path="a.txt" />',
    '<get_app_schema app="text_diff"/>',
])
def test_bare_xml_app_call_is_repaired(monkeypatch, blob) -> None:
    result, endpoint = _loop(monkeypatch, {}, [blob, "All done."])
    assert result["hints"]["protocol_repair"] == 1
    assert _PROTOCOL_REPAIR_HINT in endpoint.prompts[-1]


@pytest.mark.parametrize("answer", [
    "The changed line is value=12.",
    '<div id="x">a plain html snippet</div>',
    "Done: answer.txt written.",
])
def test_plain_answers_are_not_repaired(monkeypatch, answer) -> None:
    result, _ = _loop(monkeypatch, {}, [answer])
    assert result["hints"]["protocol_repair"] == 0
