"""E11b defaults-ceiling sweep knobs: env overrides must be opt-in only.

The production defaults must be reproduced exactly when the environment is
unset; the sweep sets one variable per arm on the server process.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import api_service.agent_runs as agent_runs  # noqa: E402
import core.diary.diary_handler as diary_handler  # noqa: E402
import core.notes.notes_handler as notes_handler  # noqa: E402
import core.past_action.past_actions as past_actions  # noqa: E402


def test_pa_display_default_and_raised(monkeypatch):
    monkeypatch.delenv("COGNITHOR_PA_DISPLAY_CHARS", raising=False)
    assert past_actions.max_display_chars() == 64000
    monkeypatch.setenv("COGNITHOR_PA_DISPLAY_CHARS", "128000")
    assert past_actions.max_display_chars() == 128000


def test_pa_display_invalid_falls_back(monkeypatch):
    monkeypatch.setenv("COGNITHOR_PA_DISPLAY_CHARS", "not-a-number")
    assert past_actions.max_display_chars() == 64000
    monkeypatch.setenv("COGNITHOR_PA_DISPLAY_CHARS", "1")
    assert past_actions.max_display_chars() == 500  # floor keeps a usable row


def test_note_tab_caps_default_and_raised(monkeypatch):
    monkeypatch.delenv("COGNITHOR_NOTE_TAB_MAX_LINES", raising=False)
    monkeypatch.delenv("COGNITHOR_NOTE_TAB_MAX_CHARS", raising=False)
    assert notes_handler._note_tab_max_lines() == 400
    assert notes_handler._note_tab_max_chars() == 64000
    monkeypatch.setenv("COGNITHOR_NOTE_TAB_MAX_LINES", "1000")
    monkeypatch.setenv("COGNITHOR_NOTE_TAB_MAX_CHARS", "128000")
    assert notes_handler._note_tab_max_lines() == 1000
    assert notes_handler._note_tab_max_chars() == 128000


def test_note_tab_caps_invalid_fall_back(monkeypatch):
    monkeypatch.setenv("COGNITHOR_NOTE_TAB_MAX_LINES", "x")
    monkeypatch.setenv("COGNITHOR_NOTE_TAB_MAX_CHARS", "y")
    assert notes_handler._note_tab_max_lines() == 400
    assert notes_handler._note_tab_max_chars() == 64000


def test_diary_tab_caps_default_and_raised(monkeypatch):
    monkeypatch.delenv("COGNITHOR_DIARY_TAB_MAX_LINES", raising=False)
    monkeypatch.delenv("COGNITHOR_DIARY_TAB_MAX_CHARS", raising=False)
    assert diary_handler._diary_tab_max_lines() == 400
    assert diary_handler._diary_tab_max_chars() == 64000
    monkeypatch.setenv("COGNITHOR_DIARY_TAB_MAX_LINES", "1000")
    monkeypatch.setenv("COGNITHOR_DIARY_TAB_MAX_CHARS", "128000")
    assert diary_handler._diary_tab_max_lines() == 1000
    assert diary_handler._diary_tab_max_chars() == 128000


def test_diary_tab_caps_invalid_fall_back(monkeypatch):
    monkeypatch.setenv("COGNITHOR_DIARY_TAB_MAX_LINES", "-5")
    monkeypatch.setenv("COGNITHOR_DIARY_TAB_MAX_CHARS", "")
    assert diary_handler._diary_tab_max_lines() == 1
    assert diary_handler._diary_tab_max_chars() == 64000


def test_goal_clamp_default_and_raised(monkeypatch):
    monkeypatch.delenv("COGNITHOR_MAX_GOAL_CHARS", raising=False)
    assert agent_runs.max_goal_chars() == 262144
    monkeypatch.setenv("COGNITHOR_MAX_GOAL_CHARS", "32000")
    assert agent_runs.max_goal_chars() == 32000


def test_goal_clamp_invalid_falls_back(monkeypatch):
    monkeypatch.setenv("COGNITHOR_MAX_GOAL_CHARS", "nope")
    assert agent_runs.max_goal_chars() == 262144
