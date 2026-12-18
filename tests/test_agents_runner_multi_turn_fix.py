"""Issue #341: ``AgentRunner`` can run a bounded multi-turn tool loop.

The old ``run()`` did one context build, one model call, one dispatch pass and
returned; app results only reached the model if an external caller started the
next turn. ``run_loop()`` keeps that exact primitive as the per-turn unit and
re-enters it while the previous turn dispatched commands, so the next prompt is
rebuilt from the live tabs + compact past actions (no transcript replay).

Fully offline: a scripted endpoint replaces ``EndpointManager.chat`` and the
script asserts a later prompt actually contains the earlier tool output.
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
        self.tracker = self

    def chat(self, messages, **kwargs):
        prompt = messages[-1].content
        self.prompts.append(prompt)
        if not self.responses:
            raise AssertionError("run_loop made an unexpected extra model call")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if callable(item):
            item = item(prompt)
        return item, UsageInfo(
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


def test_two_dependent_tool_calls_then_final_answer_stops_loop() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            def second_turn(prompt: str) -> str:
                # The note the first turn created must be visible in the
                # rebuilt context, otherwise the model cannot chain tools.
                assert "alpha-note" in prompt
                assert "first-tool-output" in prompt
                return json.dumps(
                    {"command": "write_diary", "content": "beta-diary-output"})

            def third_turn(prompt: str) -> str:
                assert "beta-diary-output" in prompt
                return "All steps finished."

            endpoint = _ScriptedEndpoint([
                json.dumps({
                    "command": "create_note",
                    "title": "alpha-note",
                    "content": "first-tool-output",
                }),
                second_turn,
                third_turn,
            ])
            result = _runner(services, endpoint).run_loop(aid, max_turns=6)

            assert result["status"] == "completed"
            assert result["turn_count"] == 3
            assert len(endpoint.prompts) == 3
            assert "finished" in result["final_response"]
            assert result["turns"][0]["command_results"][0]["command"] == "create_note"
            assert result["turns"][1]["command_results"][0]["command"] == "write_diary"
            assert result["usage"]["input_tokens"] == 30
        finally:
            stop_services(services)


def test_single_turn_run_is_unchanged_and_reports_usage() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            endpoint = _ScriptedEndpoint([
                json.dumps({"command": "create_note", "title": "one", "content": "x"}),
            ])
            result = _runner(services, endpoint).run(aid)

            assert len(endpoint.prompts) == 1
            assert result["response"] == ""
            assert result["command_results"][0]["command"] == "create_note"
            assert result["usage"]["model"] == "fake-model"
        finally:
            stop_services(services)


def test_turn_cap_stops_a_model_that_keeps_calling_tools() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            command = json.dumps(
                {"command": "create_note", "title": "loop", "content": "x"})
            endpoint = _ScriptedEndpoint([command, command, command, command])
            result = _runner(services, endpoint).run_loop(
                aid, max_turns=3, max_seconds=30)

            assert result["status"] == "max_turns"
            assert result["turn_count"] == 3
            assert len(endpoint.prompts) == 3
            assert len(services["notes_manager"].list_notes(aid)) == 3
            # Research E3: the wrap-up hint fires once, two turns before the cap.
            assert result["hints"] == {
                "protocol_repair": 0, "wrap_up": 1, "repeat": 0,
                "empty_reply": 0}
            assert result["stall_reason"] is None
        finally:
            stop_services(services)


def test_no_command_turn_completes_immediately() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            endpoint = _ScriptedEndpoint(["The task is already complete."])
            result = _runner(services, endpoint).run_loop(aid, max_turns=5)

            assert result["status"] == "completed"
            assert result["turn_count"] == 1
            assert len(endpoint.prompts) == 1
        finally:
            stop_services(services)


def test_repeated_identical_command_stalls_instead_of_looping() -> None:
    """The same command with the same result five turns in a row is a stall.

    Observed live: a model re-read a file it had already read until max_turns.
    The loop guard must stop it early and report the honest status. (E11c
    raised the threshold 3 -> 5: at 3 a goal that repeats on purpose loses its
    write; 5 still stops a no-progress loop and matches the target guard.)
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            command = json.dumps({"command": "help"})
            endpoint = _ScriptedEndpoint([command] * 8)
            result = _runner(services, endpoint).run_loop(aid, max_turns=10)

            assert result["status"] == "stalled"
            assert result["turn_count"] == 5
            assert len(endpoint.prompts) == 5
            # Research E3: the stall cause and streak are in the summary.
            assert result["stall_reason"] == "exact_repeat"
            assert result["repeat_streak"] == 5
            # The soft target guard's one-shot hint fires on the way in.
            assert result["hints"]["protocol_repair"] == 0
            assert result["hints"]["wrap_up"] == 0
        finally:
            stop_services(services)


def test_target_repeat_hint_and_stall_are_counted() -> None:
    """Research E3: a refinement loop on one target is hinted once, then stalled.

    Six executes against the same file with growing content never repeat an
    exact result signature, so only the soft target guard can catch it.
    """
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "note.txt"
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, "write_to_file")
            script = [json.dumps({
                "command": "open", "app_id": "write_to_file",
                "params": {"filePath": str(target)}})]
            script += [
                json.dumps({
                    "command": "execute", "app_id": "write_to_file",
                    "action": {"filePath": str(target), "content": "x" * n}})
                for n in range(1, 7)
            ]
            endpoint = _ScriptedEndpoint(script)
            result = _runner(services, endpoint).run_loop(aid, max_turns=12)

            assert result["status"] == "stalled"
            assert result["stall_reason"] == "target_repeat"
            assert result["target_repeat_streak"] == 6
            assert result["hints"]["repeat"] == 1
            assert result["hints"]["wrap_up"] == 0
        finally:
            stop_services(services)


def test_protocol_repair_hint_is_counted() -> None:
    """Research E3: an unexecuted tool-call dialect is counted as a repair."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            endpoint = _ScriptedEndpoint([
                "<|DSML|>tool_call name='create_note'",
                json.dumps({"command": "create_note", "title": "t", "content": "c"}),
                "Done.",
            ])
            result = _runner(services, endpoint).run_loop(aid, max_turns=6)

            assert result["status"] == "completed"
            assert result["turn_count"] == 3
            assert result["hints"]["protocol_repair"] == 1
            assert len(services["notes_manager"].list_notes(aid)) == 1
        finally:
            stop_services(services)


def test_empty_reply_is_reprompted_once_then_recovers() -> None:
    """Research E5: an empty reply gets one bounded re-prompt instead of ending.

    Cognithor SWE runs ended on a turn with reasoning tokens spent but empty
    content. A continuation prompt recovered a command in 5/5 runs, so the
    loop now re-prompts once before accepting ``empty_response``.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            endpoint = _ScriptedEndpoint([
                "",
                json.dumps({"command": "create_note",
                            "title": "t", "content": "c"}),
                "Done.",
            ])
            result = _runner(services, endpoint).run_loop(aid, max_turns=6)

            assert result["status"] == "completed"
            assert result["turn_count"] == 3
            assert result["hints"]["empty_reply"] == 1
            assert len(services["notes_manager"].list_notes(aid)) == 1
            # The retry hint is a past-action row the next prompt shows.
            assert "Empty reply" in endpoint.prompts[1]
        finally:
            stop_services(services)


def test_empty_reply_retry_is_bounded(monkeypatch) -> None:
    """One retry by default: a second empty reply ends honestly."""
    monkeypatch.setenv("COGNITHOR_EMPTY_REPLY_RETRIES", "1")
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            endpoint = _ScriptedEndpoint(["", "", "unused"])
            result = _runner(services, endpoint).run_loop(aid, max_turns=6)

            assert result["status"] == "empty_response"
            assert result["turn_count"] == 2
            assert result["hints"]["empty_reply"] == 1
            assert len(endpoint.prompts) == 2
        finally:
            stop_services(services)


def test_empty_reply_retry_can_be_disabled(monkeypatch) -> None:
    monkeypatch.setenv("COGNITHOR_EMPTY_REPLY_RETRIES", "0")
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            endpoint = _ScriptedEndpoint(["", "unused"])
            result = _runner(services, endpoint).run_loop(aid, max_turns=6)

            assert result["status"] == "empty_response"
            assert result["turn_count"] == 1
            assert result["hints"]["empty_reply"] == 0
            assert len(endpoint.prompts) == 1
        finally:
            stop_services(services)


def test_turn_target_key_ignores_result_details() -> None:
    """The soft repeat guard keys on app + target, not on evolving payloads.

    Observed live: a model rewrote the same file nine times with a new haiku
    each turn - byte counts and content differ every time, so an exact-result
    signature never repeats, but the target does.
    """
    def turn(path: str, written: int) -> dict:
        return {"command_results": [
            {"command": "execute",
             "data": {"success": True, "path": path, "bytes_written": written}},
        ]}

    assert (AgentRunner._turn_target_key(turn(r"C:\w\hello.txt", 81))
            == AgentRunner._turn_target_key(turn(r"C:\w\hello.txt", 79)))
    assert (AgentRunner._turn_target_key(turn(r"C:\w\hello.txt", 81))
            != AgentRunner._turn_target_key(turn(r"C:\w\other.txt", 81)))
    assert AgentRunner._turn_target_key({"command_results": []}) is None


def test_cancellation_and_token_budget_are_bounded_stop_conditions() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            command = json.dumps(
                {"command": "create_note", "title": "c", "content": "x"})

            cancel_endpoint = _ScriptedEndpoint([command, command, command])
            cancelled = _runner(services, cancel_endpoint).run_loop(
                aid, max_turns=5,
                should_cancel=lambda: len(cancel_endpoint.prompts) >= 1)
            assert cancelled["status"] == "cancelled"
            assert cancelled["turn_count"] == 1

            budget_endpoint = _ScriptedEndpoint([command, command, command])
            budgeted = _runner(services, budget_endpoint).run_loop(
                aid, max_turns=5, max_total_tokens=20)
            assert budgeted["status"] == "budget"
            assert budgeted["turn_count"] == 2
        finally:
            stop_services(services)


def test_transient_failures_are_retried_up_to_the_consecutive_limit() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            endpoint = _ScriptedEndpoint([
                RuntimeError("gateway down"),
                RuntimeError("gateway down"),
                "Recovered.",
            ])
            result = _runner(services, endpoint).run_loop(
                aid, max_turns=3, max_consecutive_failures=3)
            assert result["status"] == "completed"
            assert result["turn_count"] == 1

            failing = _ScriptedEndpoint([RuntimeError("a"), RuntimeError("b")])
            with pytest.raises(RuntimeError, match="b"):
                _runner(services, failing).run_loop(
                    aid, max_turns=3, max_consecutive_failures=2)
        finally:
            stop_services(services)
