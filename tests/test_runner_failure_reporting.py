"""Regression tests for agent-visible and operator-visible turn failures."""

import json
import logging
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service.handler import DbLogHandler


@pytest.mark.parametrize(
    ("command", "fields", "missing"),
    [
        ("edit_note", {}, "content"),
        ("reset_note_lifetime", {}, "max_interactions"),
        ("reset_note_lifetime", {"max_interactions": "invalid"}, "max_interactions"),
        ("reset_note_lifetime", {"max_interactions": float("inf")}, "max_interactions"),
    ],
)
def test_invalid_note_command_is_visible_and_recorded(tmp_path, command, fields, missing):
    services, agent_id = make_services(tmp_path)
    try:
        runner = AgentRunner(
            services["app_tab_mgr"], None, services["agent_mgr"],
            past_actions_svc=services["past_actions_svc"], notes_manager=services["notes_manager"],
            time_svc=services["time_svc"],
        )
        item = {"command": command, "note_id": "note-id", **fields}
        agent = services["agent_mgr"].get_agent(agent_id)
        response, _, results, _ = runner._handle_commands_in_order(json.dumps(item), agent, agent_id)
        assert not response
        assert [row["command"] for row in results] == ["error"]
        error = results[0]["data"]
        assert missing in error["error"]

        simulator = dispatch(services, agent_id, item)
        assert [row["data"] for row in simulator if row["type"] == "error"] == [error]
        recent = services["past_actions_svc"].get_recent_actions(agent_id, 2)
        assert [json.loads(row.content) for row in recent] == [error, error]
    finally:
        stop_services(services)


def test_connection_entry_failure_records_failed_turn_and_emits_error():
    @contextmanager
    def connection():
        raise OSError("database unavailable")
        yield

    endpoint = Mock()
    runner = AgentRunner(
        SimpleNamespace(_svc=SimpleNamespace(request_connection=connection)), endpoint, Mock(),
    )
    runner.event_sink = Mock()
    runner.event_run_id = "run-1"

    with pytest.raises(OSError, match="database unavailable"):
        runner.run("agent-1")

    assert endpoint.tracker.record_run.call_args.kwargs["status"] == "failed"
    runner.event_sink.assert_called_once_with("run-1", "error", {"error": "OSError: database unavailable"})
    endpoint.chat.assert_not_called()


def test_failed_event_sink_reports_event_and_run(caplog):
    runner = AgentRunner(None, None, None)
    runner.event_sink = Mock(side_effect=RuntimeError("disconnected"))
    runner.event_run_id = "run-1"

    runner.emit_event("tool_finished")

    assert "tool_finished" in caplog.text
    assert "run-1" in caplog.text


def test_interface_cache_limits_entry_count_and_size(tmp_path, monkeypatch):
    services, _ = make_services(tmp_path)
    try:
        tabs = services["app_tab_mgr"]
        monkeypatch.setattr(tabs, "_INTERFACE_CACHE_MAX_ENTRIES", 2)
        monkeypatch.setattr(tabs, "_INTERFACE_CACHE_MAX_CHARS", 8)
        for tab_id in ("first", "second", "third"):
            tabs._cache_interface(tab_id, "render-key", "preview")
        assert list(tabs._interface_cache) == ["second", "third"]

        tabs._cache_interface("third", "new-key", "long preview")
        assert list(tabs._interface_cache) == ["second"]
    finally:
        stop_services(services)


def test_failed_db_log_write_does_not_log_recursively(caplog):
    logger = logging.getLogger("test.db_log")

    def fail_write(**kwargs):
        logger.error("storage failed while writing a log")

    log_service = Mock()
    log_service.error.side_effect = fail_write
    handler = DbLogHandler(log_service)
    logger.addHandler(handler)
    try:
        logger.error("original error")
    finally:
        logger.removeHandler(handler)
        handler.close()

    log_service.error.assert_called_once()
    assert "storage failed while writing a log" in caplog.text
