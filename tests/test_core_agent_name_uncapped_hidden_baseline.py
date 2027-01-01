"""`agent.name` is bounded in the prompt and visible in the simulator (#421).

`AgentRunner.run()` prepends an identity line to every model prompt. The name
is REST-writable, so the line is built by the shared `agent_identity_line`,
which cuts the name, and the simulator prepends the same line to its context
panels (agent.md rule 3: the simulator is the contract). The file keeps its
original name.

Observation smokes, no wording snapshots: structural facts plus a functional
pass with a 5,000-char name.
"""

from __future__ import annotations

import inspect
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.command_input import MAX_AGENT_NAME_CHARS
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


def test_runner_identity_line_is_built_with_a_cap() -> None:
    """#421: run() uses the shared bounded identity builder."""
    src = inspect.getsource(AgentRunner.run)
    assert "agent_info = agent_identity_line(agent.name, agent.agent_id)" in src
    assert "context_text = agent_info + (" in src
    assert MAX_AGENT_NAME_CHARS == 120


def test_simulator_uses_the_same_identity_builder() -> None:
    """#421: panels show r['content'], which now starts with the identity."""
    src = inspect.getsource(simulator)
    assert 'Text(r.get("content", ""))' in src
    assert "_agent_identity_line(shown_name, agent_id)" in src
    # The identity JSON is assembled once for the session-start panel only.
    assert src.count("agent_info = _oj(") == 1
    assert '"name": agent.name' in src


def test_long_name_is_cut_in_both_prompt_and_sim_panel() -> None:
    """#421: 5,000-char name reaches neither the model nor the human uncut."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            services["agent_mgr"].update_agent(aid, name=LONG_NAME)
            endpoint = _CapturingEndpoint()
            _runner(services, endpoint).run(aid)
            identity = f"agent={LONG_NAME[:MAX_AGENT_NAME_CHARS]} id={aid}"
            too_long = LONG_NAME[: MAX_AGENT_NAME_CHARS + 1]

            assert endpoint.prompts
            assert endpoint.prompts[0].startswith(identity)
            assert too_long not in endpoint.prompts[0]

            # A human rehearsing the same agent sees the same bounded line.
            results = dispatch(services, aid, '{"command":"context"}')
            panels = [r.get("content", "") for r in results if r.get("type") == "context"]
            assert panels
            assert all(p.startswith(identity) for p in panels)
            assert not any(too_long in p for p in panels)
        finally:
            stop_services(services)
