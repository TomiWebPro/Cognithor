"""E6c max_past_actions clamp sweep knob: env override must be opt-in only.

The production 10,000-row cap must be reproduced exactly when the environment is
unset; the sweep sets COGNITHOR_MAX_PAST_ACTIONS_CAP on the server process.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from core.agent import command_input as ci  # noqa: E402


def test_cap_default_and_raised(monkeypatch):
    monkeypatch.delenv("COGNITHOR_MAX_PAST_ACTIONS_CAP", raising=False)
    assert ci.max_past_actions_cap() == 10000
    assert ci.clamp_max_past_actions(15000) == 10000
    assert ci.past_actions_error(10001) is not None
    monkeypatch.setenv("COGNITHOR_MAX_PAST_ACTIONS_CAP", "2000")
    assert ci.max_past_actions_cap() == 2000
    assert ci.clamp_max_past_actions(1500) == 1500
    assert ci.past_actions_error(1500) is None
    assert ci.past_actions_error(2001) is not None


def test_cap_invalid_falls_back(monkeypatch):
    monkeypatch.setenv("COGNITHOR_MAX_PAST_ACTIONS_CAP", "not-a-number")
    assert ci.max_past_actions_cap() == 10000
    monkeypatch.setenv("COGNITHOR_MAX_PAST_ACTIONS_CAP", "1")
    assert ci.max_past_actions_cap() == ci.MIN_PAST_ACTIONS


def test_help_catalog_reports_effective_cap(monkeypatch):
    monkeypatch.delenv("COGNITHOR_MAX_PAST_ACTIONS_CAP", raising=False)
    assert "max 10000" in ci.help_catalog()["config"]["description"]
    monkeypatch.setenv("COGNITHOR_MAX_PAST_ACTIONS_CAP", "2000")
    assert "max 2000" in ci.help_catalog()["config"]["description"]
