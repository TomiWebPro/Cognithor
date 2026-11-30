"""Unbounded REST-settable `agent.name` is re-paid every prompt but hidden in sim (#421).

`AgentRunner.run()` prepends `agent=<name> id=<id>` to every model prompt with no
length bound (runner.py:157-159), while the simulator prints that identity only
in the session-start panel and renders every later context panel from
`r["content"]` alone (simulator.py:1209-1214, :1240-1247). An unbounded,
REST-writable name is therefore a recurring per-turn cost that a human
rehearsing turns never sees — agent.md rule 3 makes the simulator the contract.

Observation smokes, no wording snapshots: structural facts (the uncapped
identity f-string in `run()` and the content-only later context panel) plus a
functional pass — one runner turn with a 5,000-char name whose captured prompt
carries it verbatim, and one simulator context command whose panel payload has
no `agent=` identity line. Pinned as a KNOWN BASELINE so a bounded, shared
identity builder flips these. No core, API or simulator edits.
"""

from __future__ import annotations

import inspect
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler
from sim_agent_service import simulator

LONG_NAME = "N" * 5000


class _CapturingEndpoint:
    """Minimal EndpointManager stand-in that keeps the exact prompt sent."""

    def __init__(self) -> None:
        self.tracker = self
        self.prompts: list[str] = []

    def chat(self, messages, **kwargs):
        self.prompts.append(messages[0].content)
        return "", None

    def record_run(self, **kwargs) -> None:
        pass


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


def _runner(services: dict, endpoint: _CapturingEndpoint) -> AgentRunner:
    return AgentRunner(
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


def test_runner_identity_line_is_built_without_a_cap_known_baseline() -> None:
    """KNOWN BASELINE (#421): run() builds the prompt prefix with no bound."""
    src = inspect.getsource(AgentRunner.run)
    assert 'agent_info = f"agent={agent.name} id={agent.agent_id}"' in src
    assert "context_text = agent_info + (" in src
    assert "truncate_text" not in src  # the identity line is never capped


def test_simulator_later_context_panels_omit_the_identity_line_known_baseline() -> None:
    """KNOWN BASELINE (#421): later context panels render r['content'] only."""
    src = inspect.getsource(simulator)
    assert 'Text(r.get("content", ""))' in src
    # The identity JSON is assembled once for the session-start panel only.
    assert src.count("agent_info = _oj(") == 1
    assert '"name": agent.name' in src


def test_long_name_reaches_prompt_but_not_sim_panel_known_baseline() -> None:
    """KNOWN BASELINE (#421): 5,000-char name is verbatim in the prompt, absent from sim."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            services["agent_mgr"].update_agent(aid, name=LONG_NAME)
            endpoint = _CapturingEndpoint()
            _runner(services, endpoint).run(aid)

            # The production prompt carries the entire unbounded name.
            assert endpoint.prompts
            assert endpoint.prompts[0].startswith("agent=" + LONG_NAME)
            assert LONG_NAME in endpoint.prompts[0]

            # A human rehearsing the same agent never sees that identity line.
            results = dispatch(services, aid, '{"command":"context"}')
            panels = [r.get("content", "") for r in results if r.get("type") == "context"]
            assert panels
            assert not any(("agent=" + LONG_NAME) in p for p in panels)
        finally:
            stop_services(services)
