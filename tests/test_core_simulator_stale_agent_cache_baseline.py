"""Simulator honors a revoked permission from its stale cached agent (#363).

agent.md Testing rule 3 makes the simulator the contract: a human rehearsing an
agent must see the same world production sees. The simulator caches the
selected ``AgentRecord`` and re-resolves every context/command flag from that
object on each rebuild (``_dispatch`` flags at simulator.py:415-417 and
``_ctx`` at :452), while production ``AgentRunner.run()`` reloads the
authoritative row every run and refuses a command the agent can no longer
perform. After an external update revokes
``agent_can_change_max_past_actions``, a ``config`` command driven with the
cached record still succeeds and persists a new cap; the same command through
the runner (and through a fresh simulator lookup) is rejected with no state
change. The REPL keeps one cached object for the whole session, so this is a
reachable rehearsal divergence, not a theoretical one (open issue #363).

These are observation smokes: structural facts only (result kinds and stored
cap values), never rendered wording, ids or timestamps. The drift is pinned as
a KNOWN BASELINE so a fix that resolves flags from a fresh authoritative record
can flip the stale-agent assertion to parity.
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

CONFIG = json.dumps({"command": "config", "max_past_actions": 10})
START_CAP = 15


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


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,  # command handling never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _sim_config_kind(results: list[dict]) -> str:
    """Structural outcome of a config command on the simulator path."""
    for r in results:
        if r.get("type") == "result" and r.get("command") == "config":
            return "updated"
        if r.get("type") == "error":
            return "rejected"
    raise AssertionError(f"no config outcome in {results}")


def _run_config_kind(visible: list[dict]) -> str:
    """Structural outcome of a config command on the runner path."""
    for r in visible:
        if r.get("command") == "config":
            return "updated"
        if r.get("command") == "error":
            return "rejected"
    raise AssertionError(f"no config outcome in {visible}")


def _setup_revoked(tmp: Path):
    """Build services, grant then externally revoke the config permission.

    Returns ``(services, aid, stale, fresh)`` where ``stale`` is the object a
    long-running REPL would have cached before the external revocation and
    ``fresh`` is the authoritative row production would reload.
    """
    services, _ = make_services(tmp)
    services["alarm_scheduler"].stop()
    mgr = services["agent_mgr"]
    agent = mgr.create_agent(
        name="stale-cache", agent_can_change_max_past_actions=True,
        max_past_actions=START_CAP,
    )
    aid = agent.agent_id
    stale = mgr.get_agent(aid)  # cached while the permission was still granted
    mgr.update_agent(aid, agent_can_change_max_past_actions=False)
    fresh = mgr.get_agent(aid)
    return services, aid, stale, fresh


def test_fresh_paths_reject_the_revoked_permission() -> None:
    """Control: fresh sim lookup and runner both refuse, with no cap change."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid, _stale, fresh = _setup_revoked(Path(tmp))
        try:
            sim_results = dispatch(services, aid, CONFIG)  # fresh lookup
            assert _sim_config_kind(sim_results) == "rejected"
            assert services["agent_mgr"].get_agent(aid).max_past_actions == START_CAP

            _resp, _wait, visible, _ro = _runner(services)._handle_commands_in_order(
                CONFIG, fresh, aid)
            assert _run_config_kind(visible) == "rejected"
            assert services["agent_mgr"].get_agent(aid).max_past_actions == START_CAP
        finally:
            stop_services(services)


def test_stale_cached_agent_still_grants_the_revoked_permission() -> None:
    """KNOWN BASELINE (#363): the cached record overrides the revocation.

    Drive the rejected ``config`` command first through the runner (fresh
    record) — it refuses and leaves the cap untouched. Then drive the same
    command through the simulator with the object a REPL cached before the
    revocation: it reports ``updated`` and persists a new cap. A fix that
    resolves flags from a fresh authoritative record (and fails closed for a
    deleted one) must flip the stale-agent assertion to parity.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid, stale, fresh = _setup_revoked(Path(tmp))
        try:
            _resp, _wait, visible, _ro = _runner(services)._handle_commands_in_order(
                CONFIG, fresh, aid)
            assert _run_config_kind(visible) == "rejected"
            assert services["agent_mgr"].get_agent(aid).max_past_actions == START_CAP

            from sim_agent_service.simulator import _dispatch
            stale_results = _dispatch(CONFIG, services, aid, agent=stale)
            assert _sim_config_kind(stale_results) == "updated"
            # The stale record wrote a cap that the authoritative row revoked.
            assert services["agent_mgr"].get_agent(aid).max_past_actions == 10
        finally:
            stop_services(services)
