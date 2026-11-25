"""Full-turn parity: production ``AgentRunner.run`` vs simulator ``_dispatch``.

The parity siblings drive commands through ``_handle_commands_in_order``, which
is the runner's command layer but not its whole turn: ``run()`` also rebuilds
the context before the call, saves it, records past actions and trims them at
the end. A human rehearsing the same turn in the simulator must end in the same
world, so this smoke drives one realistic multi-command turn through BOTH FULL
paths and compares the domain state it owns:

* set_alarm message clamp (500 chars),
* missing/non-string note + diary param coercion,
* an app tab opened and executed through the protocol,
* a wait with a model-supplied duration.

Observations are state we supplied (stored alarm/note/diary rows, tab app ids,
outcome shapes), never the wording of a rendered message or a result.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

FUTURE = "2099-01-01T00:00:00+00:00"
ALARM_MESSAGE = "x" * 600
NOTE_TITLE = 42          # small-model numeric title -> coerced on both paths
NOTE_CONTENT = ["a", "b"]  # list content -> coerced on both paths
DIARY_CONTENT = 12345
WAIT_DURATION = "5"      # numeric string -> coerced on both paths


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


class _Tracker:
    """No-op telemetry sink so a scripted turn still satisfies run()'s finally."""

    def record_run(self, **kwargs):
        pass


class _ScriptedEndpoint:
    """Return the submitted command batch as the model response; no LLM call."""

    def __init__(self, response: str):
        self.response = response
        self.tracker = _Tracker()

    def chat(self, *args, **kwargs):
        return self.response, None


def _runner(services: dict, response: str) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=_ScriptedEndpoint(response),
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _outcome_shapes(services: dict, aid: str) -> list:
    """Assistant outcome structure only — never ids, timestamps or wording."""
    shapes = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            shapes.append("other")
            continue
        if "error" in payload:
            shapes.append("error")
        elif payload.get("status") == "finished_waiting":
            shapes.append("wait:" + str(payload.get("duration_seconds")))
        else:
            shapes.append("keys:" + ",".join(sorted(payload)))
    return shapes


def _observed(services: dict, aid: str) -> dict:
    mgr = services["app_tab_mgr"]
    return {
        "tabs": sorted(
            t.app_id for t in mgr.list_open_apps(aid) if not t.is_persistent
        ),
        "alarm_messages": [
            len(a["message"]) for a in services["alarm_svc"].list_alarms(aid)
        ],
        "diary": [e.content for e in services["diary_svc"].list_entries(aid)],
        "notes": [
            (n["title"], n["content"]) for n in services["notes_manager"].list_notes(aid)
        ],
        "outcomes": _outcome_shapes(services, aid),
    }


def test_full_turn_leaves_same_domain_state_on_both_paths() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        (work / "a.txt").write_text("alpha")

        payloads = [
            {"command": "open", "app_id": "list_directory",
             "params": {"path": str(work)}},
            {"command": "execute", "app_id": "list_directory",
             "action": {"path": str(work)}},
            {"command": "set_alarm", "time": FUTURE, "message": ALARM_MESSAGE},
            {"command": "write_diary", "content": DIARY_CONTENT},
            {"command": "create_note", "title": NOTE_TITLE, "content": NOTE_CONTENT},
            {"command": "wait", "duration": WAIT_DURATION},
        ]
        raw = "".join(json.dumps(p) for p in payloads)

        services, _ = make_services(tmp)
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"full-turn-{path}").agent_id
                install_app(services, aid, "list_directory")
                if path == "sim":
                    dispatch(services, aid, raw)
                else:
                    _runner(services, raw).run(aid)
                observed[path] = _observed(services, aid)

            # The simulator is the contract: a human rehearsing the turn sees
            # exactly the state the production runner leaves behind.
            assert observed["sim"] == observed["run"]

            state = observed["run"]
            assert state["tabs"] == ["__note__", "list_directory"]
            assert state["alarm_messages"] == [500]  # clamp, not the raw 600
            assert state["diary"] == [str(DIARY_CONTENT)]
            assert state["notes"] == [(str(NOTE_TITLE), str(NOTE_CONTENT))]
            assert "wait:5.0" in state["outcomes"]
        finally:
            stop_services(services)
