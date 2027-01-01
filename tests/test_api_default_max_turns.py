"""Q03/08 defaults: API max_turns default is a floor for legitimate work, not a tight cap."""

from __future__ import annotations

from api_service.agent_runs import DEFAULT_MAX_TURNS, MAX_TURNS_CAP
from api_service.routers.agents_router import _run_options


def test_api_default_max_turns_allows_legitimate_work():
    """6 turns truncated 4/6 realworld runs; 12 passed 6/6 at <=12 turns."""
    assert DEFAULT_MAX_TURNS == 12
    assert 1 < DEFAULT_MAX_TURNS < MAX_TURNS_CAP
    opts = _run_options({"goal": "write a report"})
    assert opts["max_turns"] == 12
    assert opts["max_seconds"] == 300.0
    assert opts["temperature"] == 0.7


def test_api_max_turns_explicit_values_and_high_ceiling():
    assert _run_options({"goal": "x", "max_turns": 6})["max_turns"] == 6
    assert _run_options({"goal": "x", "max_turns": 20})["max_turns"] == 20
    assert _run_options({"goal": "x", "max_turns": 999})["max_turns"] == MAX_TURNS_CAP
