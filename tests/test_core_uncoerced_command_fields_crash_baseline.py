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
import sqlite3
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


def test_no_shared_tab_label_coercion_known_baseline() -> None:
    """KNOWN BASELINE (#485): only app_id has a shared coercion helper."""
    src = inspect.getsource(command_input)
    assert "def coerce_app_id(value):" in src
    assert "coerce_tab_label" not in src

    cap = inspect.getsource(app_manager._cap_tab_label)
    assert "if not isinstance(tab_label, str):" in cap
    assert "return tab_label" in cap  # non-strings pass straight through
    assert "coerce" not in cap


def test_both_open_paths_pass_raw_tab_label_known_baseline() -> None:
    """KNOWN BASELINE (#485): neither open path coerces tab_label."""
    runner_open = inspect.getsource(AgentRunner._do_open_app)
    sim_open = inspect.getsource(simulator._handle_open)
    assert 'tab_label = cmd.get("tab_label")' in runner_open  # raw, uncoerced
    assert 'tab_label = args.get("tab_label")' in sim_open  # raw, uncoerced
    for src in (runner_open, sim_open):
        assert "tab_label=tab_label" in src
        assert "except ValueError" in src
        assert "coerce_tab_label" not in src


def test_execute_reads_app_id_raw_in_both_dispatch_paths_known_baseline() -> None:
    """KNOWN BASELINE (#485): execute skips the #207 open-path coercion."""
    runner_exec = inspect.getsource(AgentRunner._do_execute)
    runner_open = inspect.getsource(AgentRunner._do_open_app)
    assert 'app_id = cmd.get("app_id", "")' in runner_exec
    assert 'not app_id.startswith("__")' in runner_exec
    assert "coerce_app_id" in runner_open  # open was hardened, execute was not
    assert "coerce_app_id" not in runner_exec

    sim_src = (Path(ROOT) / "sim_agent_service" / "simulator.py").read_text(encoding="utf-8")
    sim_dispatch = inspect.getsource(simulator._dispatch)
    sim_open = inspect.getsource(simulator._handle_open)
    assert 'app_id = item.get("app_id", "")' in sim_dispatch
    assert 'not app_id.startswith("__")' in sim_dispatch
    assert "_coerce_app_id" in sim_open
    assert "_coerce_app_id" not in sim_dispatch


def test_simulator_malformed_open_tab_label_raises_known_baseline() -> None:
    """KNOWN BASELINE (#485): a non-string tab_label escapes _dispatch."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            for bad in ({"a": "x"}, ["x"]):
                with pytest.raises(sqlite3.ProgrammingError):
                    dispatch(services, aid, {
                        "command": "open", "app_id": "__notes__", "tab_label": bad,
                    })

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


def test_simulator_malformed_execute_app_id_raises_known_baseline() -> None:
    """KNOWN BASELINE (#485): a non-string execute app_id escapes _dispatch."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            for bad in ({"a": "x"}, 7, None):
                with pytest.raises(AttributeError):
                    dispatch(services, aid, {
                        "command": "execute", "app_id": bad, "action": {},
                    })

            # Control: a string id takes the bounded not-installed error path.
            results = dispatch(services, aid, {
                "command": "execute", "app_id": "no_such_app_zzz", "action": {},
            })
            assert any(r.get("type") == "error" for r in results)
        finally:
            stop_services(services)


def test_runner_rethrows_malformed_commands_known_baseline() -> None:
    """KNOWN BASELINE (#485): production re-raises both crashes after logging."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            with pytest.raises(sqlite3.ProgrammingError):
                _runner(services, _block({
                    "command": "open", "app_id": "__notes__", "tab_label": {"a": "x"},
                })).run(aid)
            with pytest.raises(AttributeError):
                _runner(services, _block({
                    "command": "execute", "app_id": {"a": "x"}, "action": {},
                })).run(aid)
        finally:
            stop_services(services)
