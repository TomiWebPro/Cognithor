"""Agent names are bounded and visible on both paths (#421).

Issue #421: an unbounded REST-settable name was re-paid in every production
prompt but hidden from the simulator. Names are now capped at 120 chars at
the write boundary (rejected by the API, clamped by the manager) and both
dispatch paths render the same bounded identity line.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from agents_service.database import MAX_AGENT_NAME_CHARS, cap_agent_name
from app_check import dispatch, make_services, stop_services
from core.agent.command_input import MAX_AGENT_NAME_CHARS as CI_CAP
from core.agent.command_input import agent_identity_line


def test_caps_agree_and_clamp() -> None:
    """The shared cap is 120 chars on both layers."""
    assert MAX_AGENT_NAME_CHARS == 120
    assert CI_CAP == 120
    assert cap_agent_name("x" * 200) == "x" * 120
    assert agent_identity_line("y" * 200, "id1") == f"agent={'y' * 120} id=id1"


def test_manager_clamps_oversized_names() -> None:
    """Oversized names never persist, even past the API."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            mgr = services["agent_mgr"]
            agent = mgr.create_agent(name="n" * 500)
            assert len(agent.name) == 120
            updated = mgr.update_agent(agent.agent_id, name="m" * 500)
            assert len(updated.name) == 120
        finally:
            stop_services(services)


def test_simulator_context_shows_identity_line() -> None:
    """Every simulator context panel carries the bounded identity line."""
    import logging

    from log_service import DbLogHandler

    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            services, aid = make_services(Path(tmp))
            try:
                services["alarm_scheduler"].stop()
                agent = services["agent_mgr"].get_agent(aid)
                results = dispatch(services, aid, {"command": "context"})
                ctx = next(r["content"] for r in results
                           if r.get("type") == "context")
                assert ctx.startswith(f"agent={agent.name} id={aid}")
            finally:
                stop_services(services)
    finally:
        root.handlers = saved
