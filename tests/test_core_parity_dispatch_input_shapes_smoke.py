"""Smoke: malformed batch items cannot block a canonical command on either path.

``_dispatch`` has a dedicated branch for a non-dict item in a JSON array
(simulator.py:499-508): it records a bounded error and moves on. No sibling test
submits a batch containing a scalar, so it was never shown that the following
canonical command still runs there as it does in ``AgentRunner``'s brace scan.
A human rehearsing a malformed batch must see the same resulting domain state.

Observations are state we set — stored note rows and the presence/shape of an
error past-action payload — never the wording of a result or interface.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see siblings)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


class _CaptureEndpoint:
    def __init__(self, response: str):
        self.response = response
        self.tracker = self

    def chat(self, messages, **kwargs):
        return self.response, None

    def record_run(self, **kwargs):
        pass


def _runner(services: dict, response: str) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=_CaptureEndpoint(response),
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _note_rows(services: dict, aid: str) -> list[tuple]:
    return [(n["title"], n["content"]) for n in services["notes_manager"].list_notes(aid)]


def test_non_dict_batch_item_does_not_block_canonical_sibling() -> None:
    """A scalar before create_note leaves the same note state on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"shape-{path}").agent_id
                items = [42, {"command": "create_note", "title": "after", "content": "c"}]
                if path == "sim":
                    dispatch(services, aid, items)
                else:
                    _runner(services, "".join(json.dumps(i) for i in items)).run(aid)
                observed[path] = _note_rows(services, aid)
            assert observed["sim"] == observed["run"] == [("after", "c")]
        finally:
            stop_services(services)


def test_non_dict_batch_item_records_a_bounded_error_in_simulator() -> None:
    """The rejected scalar is visible as an error + raw payload past action."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            dispatch(services, aid, [42, {"command": "create_note", "title": "ok", "content": "c"}])
            payloads = []
            for row in services["past_actions_svc"].get_recent_actions(aid, 50):
                if row.role != "assistant":
                    continue
                try:
                    payloads.append(json.loads(row.content))
                except (ValueError, TypeError):
                    pass
            errors = [p for p in payloads if isinstance(p, dict) and "error" in p]
            assert len(errors) == 1
            assert set(errors[0]) == {"error", "raw"}
            assert len(_note_rows(services, aid)) == 1
        finally:
            stop_services(services)


def test_top_level_scalar_leaves_domain_state_unchanged_on_both_paths() -> None:
    """A bare scalar is not a command: neither path mutates stored state."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"scalar-{path}").agent_id
                if path == "sim":
                    dispatch(services, aid, 42)
                else:
                    _runner(services, "42").run(aid)
                observed[path] = (
                    _note_rows(services, aid),
                    len(services["alarm_svc"].list_alarms(aid)),
                )
            assert observed["sim"] == observed["run"] == ([], 0)
        finally:
            stop_services(services)
