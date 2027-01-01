"""Smoke: the diary tab stays a bounded tail of a growing entry in the context.

The diary is a persistent system tab rebuilt on every turn, so a growing entry
would otherwise be repaid in prompt tokens each turn (VISION.md "waste"). This
file observes one context-window build with a long entry and checks that:

* the rebuilt ``__diary__`` section carries only the recent tail of the body;
* the oldest lines are absent from the rebuilt context but still reachable
  through ``list_diary`` (storage is untouched);
* a small entry is rendered in full and an empty entry carries no body;
* the simulator and production runners render the same diary section.

Observations are content-presence and counts, never the exact wording of the
truncation notice or command hints.
"""

from __future__ import annotations

import json
import logging
import re
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from core.diary.diary_handler import _DIARY_TAB_MAX_LINES
from log_service import DbLogHandler

MARKER = re.compile(r"SECRET-LINE-\d+")
# More lines than the tab's line cap, so the oldest ones must be dropped.
LONG_LINES = _DIARY_TAB_MAX_LINES + 50


def _long_content() -> str:
    return "\n".join(f"SECRET-LINE-{i:04d}-" + ("x" * 25)
                     for i in range(1, LONG_LINES + 1))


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


def _context_via_sim(services: dict, aid: str) -> str:
    results = dispatch(services, aid, {"command": "context"})
    return [r["content"] for r in results if r["type"] == "context"][0]


def _diary_section(ctx: str) -> str:
    """Isolate the rebuilt ``__diary__`` tab section from a context string."""
    lines = ctx.splitlines()
    start = next(i for i, line in enumerate(lines)
                 if line.startswith("[tab ") and "[Diary]" in line)
    end = next((i for i in range(start + 1, len(lines))
                if lines[i].startswith("[tab ")), len(lines))
    return "\n".join(lines[start:end])


def _listed_content(services: dict, aid: str) -> str:
    results = dispatch(services, aid, {"command": "list_diary"})
    data = [r["data"] for r in results if r.get("command") == "list_diary"][0]
    return data["entries"][0]["content"]


def test_long_entry_renders_bounded_tail_only() -> None:
    """Only the recent lines appear in the rebuilt context; storage keeps all."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            content = _long_content()
            services["diary_svc"].append_diary(aid, content)

            section = _diary_section(_context_via_sim(services, aid))
            rendered = MARKER.findall(section)
            assert rendered  # the entry is visible
            assert len(rendered) <= _DIARY_TAB_MAX_LINES  # bounded tail
            assert f"SECRET-LINE-{LONG_LINES:04d}-" in section  # newest kept
            assert "SECRET-LINE-0001-" not in section  # oldest dropped
            assert "truncated" in section  # the bound is observable to the agent

            # list_diary reaches the lines the tab dropped (it has its own
            # per-entry cap, so it need not return the whole day).
            assert "SECRET-LINE-0001-" in _listed_content(services, aid)
            stored = services["diary_svc"].list_entries(aid)[0].content
            assert stored == content  # compaction never touches storage
        finally:
            stop_services(services)


def test_small_entry_full_and_empty_entry_has_no_body() -> None:
    """A short entry is shown in full; an empty diary shows no entry body."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            empty = _diary_section(_context_via_sim(services, aid))
            assert not MARKER.search(empty)
            assert "truncated" not in empty

            small = "SECRET-LINE-01-alpha\nSECRET-LINE-02-beta"
            services["diary_svc"].append_diary(aid, small)
            section = _diary_section(_context_via_sim(services, aid))
            assert len(MARKER.findall(section)) == 2
            assert "SECRET-LINE-01" in section and "SECRET-LINE-02" in section
            assert "truncated" not in section
            assert _listed_content(services, aid) == small
        finally:
            stop_services(services)


def test_diary_section_same_on_both_context_paths() -> None:
    """Simulator and production runners render the same bounded diary section."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"diaryctx-{path}").agent_id
                services["diary_svc"].append_diary(aid, _long_content())
                if path == "sim":
                    ctx = _context_via_sim(services, aid)
                else:
                    agent = services["agent_mgr"].get_agent(aid)
                    ctx = _runner(services)._build_agent_context(aid, agent, 15)
                section = _diary_section(ctx)
                assert 0 < len(MARKER.findall(section)) <= _DIARY_TAB_MAX_LINES
                assert "SECRET-LINE-0001-" not in section
                observed[path] = section
            # Both sections render the same live entry; only the surrounding
            # agent id differs, which the diary section itself never shows.
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
