"""set_time command drives the simulated clock on both dispatch paths (#334).

``PUT /time/config`` used to be the only clock control — global, REST-only, with
no brace command and no cause line. ``set_time`` (``real_epoch`` /
``agent_epoch`` / ``ratio``) now delegates to the shared ``TimeService`` on both
``AgentRunner`` and ``simulator._dispatch``, records one bounded outcome row on
each path, and the ``__time__`` tab renders one canonical ``Last change:``
line from ``TimeService.last_change`` (written inside ``set_config``, so REST +
commands are all covered).

Observations are structured payloads / past-action rows / tab lines — never
wording or log text (agent.md Testing rules).
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, result_of, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler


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
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, agent_id: str, path: str, payload: dict):
    """Run one command on the sim or production path; return (results, outcomes)."""
    if path == "sim":
        results = dispatch(services, agent_id, payload)
        return results, _outcomes(services, agent_id)
    agent = services["agent_mgr"].get_agent(agent_id)
    _, _, visible, _ = _runner(services)._handle_commands_in_order(
        json.dumps(payload), agent, agent_id)
    return visible, _outcomes(services, agent_id)


def _outcomes(services: dict, agent_id: str) -> list[dict]:
    rows = services["past_actions_svc"].get_recent_actions(agent_id, 50)
    parsed = []
    for r in rows:
        if r.role != "assistant":
            continue
        try:
            parsed.append(json.loads(r.content))
        except (ValueError, TypeError):
            parsed.append({"raw": r.content})
    return parsed


def _context(services: dict, agent_id: str) -> str:
    results = dispatch(services, agent_id, {"command": "context"})
    for r in results:
        if r.get("type") == "context" and isinstance(r.get("content"), str):
            return r["content"]
    raise AssertionError(f"no context observation in {results!r}")


def test_set_time_succeeds_on_both_paths_with_cause_row_and_tab_line() -> None:
    """A set_time command applies the clock, records one row, tabs the cause."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"clock-{path}").agent_id
                payload = {
                    "command": "set_time",
                    "agent_epoch": "2030-06-15T12:00:00+00:00",
                    "ratio": 2.0,
                }
                before = len(_outcomes(services, aid))
                results, _ = _drive(services, aid, path, payload)
                if path == "sim":
                    data = result_of(results, "set_time")
                else:
                    data = next(
                        r["data"] for r in results if r.get("command") == "set_time")
                # Bounded result payload: the three applied values only.
                assert data["success"] is True
                assert data["agent_epoch"].startswith("2030-06-15T12:00:00")
                assert data["ratio"] == 2.0
                assert set(data) <= {"success", "real_epoch", "agent_epoch", "ratio"}
                # One compact past-action row on the acting agent's stream.
                rows = _outcomes(services, aid)
                assert len(rows) == before + 1
                assert rows[-1].get("success") is True
                assert rows[-1].get("ratio") == 2.0
                # The rebuilt __time__ tab names the last clock change.
                ctx = _context(services, aid)
                assert "Last change:" in ctx
                assert "2030-06-15" in ctx
        finally:
            stop_services(services)


def test_set_time_numeric_string_ratio_accepted_like_rest() -> None:
    """A numeric-string ratio coerces via float(), exactly like PUT /time/config."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"stratio-{path}").agent_id
                results, _ = _drive(services, aid, path, {
                    "command": "set_time", "ratio": "2.0",
                })
                if path == "sim":
                    data = result_of(results, "set_time")
                else:
                    data = next(
                        r["data"] for r in results if r.get("command") == "set_time")
                assert data["success"] is True
                assert data["ratio"] == 2.0
        finally:
            stop_services(services)


def test_set_time_invalid_ratio_rejected_with_parity() -> None:
    """Bad ratios are rejected identically on both paths; the clock is untouched."""
    for ratio in ("bogus", 0, -5, 1e18, float("inf")):
        with tempfile.TemporaryDirectory() as tmp:
            services, _ = make_services(Path(tmp))
            try:
                services["alarm_scheduler"].stop()
                seen: dict[str, list[dict]] = {}
                for path in ("sim", "run"):
                    aid = services["agent_mgr"].create_agent(
                        name=f"badratio-{path}").agent_id
                    cfg_before = services["time_svc"].get_config()
                    count_before = len(_outcomes(services, aid))
                    _, outcomes = _drive(services, aid, path, {
                        "command": "set_time", "ratio": ratio,
                    })
                    seen[path] = outcomes
                    # Rejected with a bounded error row, clock unchanged.
                    assert len(outcomes) == count_before + 1
                    assert "error" in outcomes[-1]
                    assert services["time_svc"].get_config() == cfg_before
                assert seen["sim"] == seen["run"]
            finally:
                stop_services(services)


def test_set_time_requires_at_least_one_field_on_both_paths() -> None:
    """An empty set_time is the same observable rejection on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            seen: dict[str, list[dict]] = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"nofield-{path}").agent_id
                _, outcomes = _drive(services, aid, path, {"command": "set_time"})
                seen[path] = outcomes
                assert len(outcomes) == 1
                assert "At least one field" in outcomes[-1].get("error", "")
            assert seen["sim"] == seen["run"]
        finally:
            stop_services(services)
