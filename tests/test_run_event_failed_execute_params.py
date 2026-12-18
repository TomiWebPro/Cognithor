"""Failed ``execute`` params reach the live run-event lane (E4c prerequisite).

The realworld autopsy (E4c) could only show that several command shapes are
silently accepted as an empty path, because the run-event lane recorded
``tool_finished`` without the model's params. This pins the added payload: a
failed execute carries its model-supplied params (bounded), a successful one
does not, and long payloads are elided instead of flooding the event log.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from api_service.run_events import RunEventLog, redact_event_data
from core.agent.runner import AgentRunner, _bounded_params_for_event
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
    """Replays canned assistant replies; tracks runs like the real manager."""

    def __init__(self, replies: list[str]):
        self.tracker = self
        self._replies = list(replies)

    def chat(self, messages, **kwargs):
        text = self._replies.pop(0) if self._replies else "all done"
        return text, UsageInfo(
            input_tokens=5, output_tokens=3, cost=0.0, model="fake")

    def record_run(self, **kwargs):
        pass


def _runner(services: dict, endpoint, sink=None) -> AgentRunner:
    runner = AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=endpoint,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )
    runner.event_sink = sink
    return runner


def test_failed_execute_params_reach_tool_finished_event() -> None:
    """The live lane carries the shape and value of a failed execute."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "read_from_file")
            reply = json.dumps({
                "command": "execute",
                "app_id": "read_from_file",
                "action": {"filePath": ""},
            })
            seen: list[dict] = []
            log = RunEventLog()

            def sink(run_id, event_type, data):
                seen.append(log.append(run_id, aid, event_type, data))

            runner = _runner(services, _ScriptedEndpoint([reply]), sink)
            runner.run_loop(aid, max_turns=3, run_id="run-params-1")

            tool_events = [e for e in seen if e["type"] == "tool_finished"]
            failed = [e for e in tool_events if not e["data"]["ok"]]
            assert failed, tool_events
            params = failed[0]["data"]["params"]
            assert params["app_id"] == "read_from_file"
            assert params["action"] == {"filePath": ""}
            # JSON-safe through the log's own redaction as well.
            json.dumps(log.read("run-params-1", aid))
        finally:
            stop_services(services)


def test_flat_failed_execute_shape_is_preserved() -> None:
    """A flat ``filePath`` beside ``app_id`` is recorded where it was sent."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "read_from_file")
            agent = services["agent_mgr"].get_agent(aid)
            raw = json.dumps({
                "command": "execute",
                "app_id": "read_from_file",
                "filePath": "",
            })
            _resp, _wait, visible, _only = _runner(
                services, None)._handle_commands_in_order(raw, agent, aid)

            entry = [e for e in visible
                     if e.get("command") in ("execute", "error")][0]
            assert entry["params"]["filePath"] == ""
            assert "action" not in entry["params"]
        finally:
            stop_services(services)


def test_successful_execute_carries_no_params() -> None:
    """Only failures carry params - successes stay as lean as before."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "read_from_file")
            target = Path(tmp) / "note.txt"
            target.write_text("hello", encoding="utf-8")
            agent = services["agent_mgr"].get_agent(aid)
            raw = json.dumps({
                "command": "execute",
                "app_id": "read_from_file",
                "action": {"filePath": str(target)},
            })
            _resp, _wait, visible, _only = _runner(
                services, None)._handle_commands_in_order(raw, agent, aid)

            entry = [e for e in visible if e.get("command") == "execute"][0]
            assert "error" not in entry["data"]
            assert "params" not in entry
        finally:
            stop_services(services)


def test_long_payload_is_elided_but_shape_kept() -> None:
    big = "x" * 5000
    out = _bounded_params_for_event({
        "app_id": "write_to_file",
        "action": {"filePath": "/tmp/a.txt", "content": big},
    })
    assert out["action"]["filePath"] == "/tmp/a.txt"
    assert len(out["action"]["content"]) < 400
    assert "5000 chars" in out["action"]["content"]
    json.dumps(redact_event_data(out))


def test_result_failure_predicate_ignores_empty_error() -> None:
    """An empty ``error`` field is success; a real error or success:false is not."""
    from core.agent.runner import _result_is_failure

    assert not _result_is_failure({"success": True, "error": ""})
    assert not _result_is_failure({"value": 1})
    assert _result_is_failure({"success": False, "error": "boom"})
    assert _result_is_failure({"success": False})
    assert _result_is_failure({"error": "missing required parameter"})


def test_successful_execute_with_empty_error_is_ok_in_event() -> None:
    """agent_mail keeps ``error: ""`` on success - the event must say ok.

    Live E12 smoke: every successful agent_mail execute was logged as
    ``ok: false`` (and carried params) because the lane tested for the
    presence of the error key instead of its value.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "agent_mail")
            reply = json.dumps({
                "command": "execute",
                "app_id": "agent_mail",
                "params": {"op": "inbox"},
            })
            seen: list[dict] = []
            log = RunEventLog()

            def sink(run_id, event_type, data):
                seen.append(log.append(run_id, aid, event_type, data))

            runner = _runner(services, _ScriptedEndpoint([reply]), sink)
            runner.run_loop(aid, max_turns=3, run_id="run-mail-ok-1")

            mail_events = [e for e in seen if e["type"] == "tool_finished"
                           and e["data"].get("app_id") == "agent_mail"]
            assert mail_events, seen
            assert mail_events[0]["data"]["ok"] is True
            assert "params" not in mail_events[0]["data"]
        finally:
            stop_services(services)
