"""Unbounded note title re-rendered in every `__note__` context rebuild (#251).

`NoteTabHandler.generate_interface` caps the note *body* preview (issue #199)
but interpolates the raw DB `title` straight into the `[Note: ...]` header.
`create_note`/`edit_note` accept `title` with no length bound on either path;
the #242 cap applies to the open tab's `tab_label`, not to this stored title.
Because `__`-prefixed system tabs are exempt from the global context budget,
the full title is paid on EVERY turn (open issue #251).

These are observation smokes: structural facts only (a header line's length
and the presence of the full title), never rendered wording, ids or timestamps.
The bloat is pinned as a KNOWN BASELINE so a core fix that caps the title at
both input choke points (and in the renderer) can flip the assertion.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services

# Well above the 120-char tab-label cap, small enough to keep the suite fast.
LONG_TITLE = "T" * 5000


def _context(services: dict, agent_id: str) -> str:
    return services["app_tab_mgr"].get_agent_context(
        agent_id, notes_manager=services["notes_manager"])


def _note_header(context: str) -> str:
    """The rendered `[Note: ...]` section header line."""
    for line in context.splitlines():
        if "[Note: " in line:
            return line
    raise AssertionError("no [Note: ...] header in rebuilt context")


def test_short_title_header_stays_small() -> None:
    """Control: a short title renders a small, bounded header."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name="note-title-short").agent_id
            dispatch(services, aid,
                     {"command": "create_note", "title": "brief", "content": "short"})

            header = _note_header(_context(services, aid))
            assert "[Note: brief]" in header
            assert len(header) < 200
        finally:
            stop_services(services)


def test_long_title_is_rendered_verbatim_every_turn() -> None:
    """FIXED (#251): the header carries a bounded preview, not the full title.

    The body preview stays capped, and the `[Note: ...]` header now carries
    at most 120 chars of title plus a truncation marker on every turn.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name="note-title-long").agent_id
            dispatch(services, aid,
                     {"command": "create_note", "title": LONG_TITLE, "content": "short"})

            context = _context(services, aid)
            header = _note_header(context)

            assert LONG_TITLE not in context
            assert len(header) <= 200
            assert "truncated" in header
        finally:
            stop_services(services)
