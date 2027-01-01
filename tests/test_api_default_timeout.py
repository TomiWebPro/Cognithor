"""Q03/08 defaults: API timeout default aligns with max_turns=12 / max_tokens=32768."""

from __future__ import annotations

from api_service.agent_runs import DEFAULT_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS
from api_service.routers.agents_router import _run_options


def test_api_default_timeout_allows_legitimate_work():
    """12/26 passing hy4-flash realworld runs exceeded 120 s (max 157.0 s)."""
    assert DEFAULT_TIMEOUT_SECONDS == 300.0
    assert 120.0 < DEFAULT_TIMEOUT_SECONDS < MAX_TIMEOUT_SECONDS
    opts = _run_options({"goal": "write a report"})
    assert opts["max_seconds"] == 300.0


def test_api_timeout_explicit_values_and_high_ceiling():
    assert _run_options({"goal": "x", "timeout_seconds": 120.0})["max_seconds"] == 120.0
    assert _run_options({"goal": "x", "timeout_seconds": 600.0})["max_seconds"] == 600.0
    assert _run_options({"goal": "x", "timeout_seconds": 99999.0})["max_seconds"] == MAX_TIMEOUT_SECONDS
