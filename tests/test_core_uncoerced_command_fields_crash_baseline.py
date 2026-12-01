"""Two uncoerced model command fields kill the turn on BOTH dispatch paths (#485).

Issue #207 added ``coerce_app_id()`` to the shared input normalizer but applied
it only to ``open``. Two sibling model-controlled fields still reach
type-sensitive code uncoerced, and one malformed command aborts the entire turn:

* ``tab_label`` (dict/list) — ``_cap_tab_label()`` passes non-strings through,
  then ``open_app()`` binds the raw value into SQLite. The resulting
  ``ProgrammingError`` escapes because both ``AgentRunner._do_open_app`` and
  ``simulator._handle_open`` catch only ``ValueError``.
* ``execute`` ``app_id`` (dict/int/None) — ``app_id.startswith("__")`` runs on the
  raw value before any handler lookup, raising ``AttributeError`` in both
  ``AgentRunner._do_execute`` and ``simulation._dispatch``.

Production re-raises after recording a failed run, and the simulator lets the
exception out of ``_dispatch`` — no bounded result, no refreshed context, no
observation at all. These are KNOWN BASELINE observation smokes (agent.md rule
1: observe, don't assert wording): pin the missing shared coercion, the raw
reads on both paths, and real dispatch/run observations of the exceptions plus
clean-string controls. No core edits, no issue Status flips; a fix that coerces
both fields on both paths flips these pins.
"""

from __future__ import annotations

import inspect
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import ROOT, dispatch, make_services, stop_services
from core.agent import command_input
from core.agent.runner import AgentRunner
from core.app import app_manager
from log_service import DbLogHandler
from sim_agent_service import simulator


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


class _CaptureEndpoint:
    """Minimal EndpointManager stand-in: the model 'emits' our command block."""

    def __init__(self, raw: str) -> None:
        self.raw = raw
        self.tracker = self

    def chat(self, messages, **kwargs):
        return self.raw, None

    def record_run(self, **kwargs):
        pass


def _runner(services: dict, raw: str) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=_CaptureEndpoint(raw),
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _block(payload: dict) -> str:
    return "```json\n" + json.dumps(payload) + "\n```"


def test_shared_tab_label_coercion_exists() -> None:
    """Parity (#485): tab_label has the same shared coercion as app_id."""
    src = inspect.getsource(command_input)
    assert "def coerce_app_id(value):" in src
    assert "def coerce_tab_label(value):" in src

    # The choke point coerces non-strings instead of passing them through.
    cap = inspect.getsource(app_manager._cap_tab_label)
    assert "if not isinstance(tab_label, str):" in cap
    assert 'return ""' in cap


def test_both_open_paths_coerce_tab_label() -> None:
    """Parity (#485): both open paths coerce the label before open_app."""
    runner_open = inspect.getsource(AgentRunner._do_open_app)
    sim_open = inspect.getsource(simulator._handle_open)
    assert 'tab_label = cmd.get("tab_label")' in runner_open
    assert '_coerce_tab_label(args.get("tab_label"))' in sim_open
    for src in (runner_open, sim_open):
        assert "tab_label=tab_label" in src
        assert "except ValueError" in src
        assert "coerce_tab_label" in src


def test_execute_coerces_app_id_in_both_dispatch_paths() -> None:
    """Parity (#485): execute shares the #207 open-path coercion."""
    runner_exec = inspect.getsource(AgentRunner._do_execute)
    runner_open = inspect.getsource(AgentRunner._do_open_app)
    assert 'app_id = cmd.get("app_id", "")' in runner_exec
    assert 'not app_id.startswith("__")' in runner_exec
    assert "coerce_app_id" in runner_open  # open was hardened ...
    assert "coerce_app_id" in runner_exec  # ... and execute now shares it

    sim_src = (Path(ROOT) / "sim_agent_service" / "simulator.py").read_text(encoding="utf-8")
    # _dispatch is a thin scoped-connection wrapper since #554; the command
    # handling lives in _dispatch_inner.
    sim_dispatch = inspect.getsource(simulator._dispatch_inner)
    sim_open = inspect.getsource(simulator._handle_open)
    assert 'app_id = item.get("app_id", "")' in sim_dispatch
    assert 'not app_id.startswith("__")' in sim_dispatch
    assert "_coerce_app_id" in sim_open
    assert "_coerce_app_id" in sim_dispatch


def test_simulator_malformed_open_tab_label_bounded() -> None:
    """Parity (#485): a non-string tab_label is coerced, never raised."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            for bad in ({"a": "x"}, ["x"]):
                results = dispatch(services, aid, {
                    "command": "open", "app_id": "__notes__", "tab_label": bad,
                })
                # No exception: the command opens with a coerced empty label.
                assert any(
                    r.get("type") == "result" and r.get("data", {}).get("status") == "opened"
                    for r in results
                )

            # Control: a string label still yields the ordinary bounded result.
            results = dispatch(services, aid, {
                "command": "open", "app_id": "__notes__", "tab_label": "clean",
            })
            assert any(
                r.get("type") == "result" and r.get("data", {}).get("status") == "opened"
                for r in results
            )
        finally:
            stop_services(services)


def test_simulator_malformed_execute_app_id_bounded() -> None:
    """Parity (#485): a non-string execute app_id takes the denial path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            for bad in ({"a": "x"}, 7, None):
                results = dispatch(services, aid, {
                    "command": "execute", "app_id": bad, "action": {},
                })
                # No exception: the bounded not-installed denial is emitted.
                assert any(r.get("type") == "error" for r in results)
                rows = services["past_actions_svc"].get_recent_actions(aid, 50)
                assert any("is not installed or not enabled" in (r.content or "")
                           for r in rows)

            # Control: a string id takes the bounded not-installed error path.
            results = dispatch(services, aid, {
                "command": "execute", "app_id": "no_such_app_zzz", "action": {},
            })
            assert any(r.get("type") == "error" for r in results)
        finally:
            stop_services(services)


def test_runner_malformed_commands_stay_bounded() -> None:
    """Parity (#485): production records a failed run row, never re-raises."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            # A non-string tab_label opens with a coerced label; the turn
            # completes instead of raising ProgrammingError.
            _runner(services, _block({
                "command": "open", "app_id": "__notes__", "tab_label": {"a": "x"},
            })).run(aid)
            # A non-string execute app_id takes the denial path; the turn
            # completes instead of raising AttributeError.
            _runner(services, _block({
                "command": "execute", "app_id": {"a": "x"}, "action": {},
            })).run(aid)
        finally:
            stop_services(services)
