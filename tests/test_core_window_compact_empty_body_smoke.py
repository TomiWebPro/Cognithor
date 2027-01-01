"""Window build: a tab section with no body has nothing to compact.

``_compact_tab_section`` (core/app/app_manager.py:60-70) returns the input
unchanged when the first newline is missing or nothing follows it. Siblings pin
the no-newline and multi-line-body cases; a header with an *empty* body
(``"[tab 1] [X]\\n"``) is the other early-return branch and was never observed.
An ephemeral tab whose interface ends right after its header must therefore
keep its full section even under a budget tight enough to compact a fat
multi-line tab beside it, and stored ``interface_text`` must stay untouched.

Observations are the exact sections we injected and stored tab text — never the
wording of the compaction marker or a header.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandler, _compact_tab_section
from core.app.context_render import _COMPACT_PREVIEW_CHARS
from log_service import DbLogHandler

APP = "list_directory"
HEADER = "[tab 1] [X]"
EMPTY_MARKER = "EMPTY_BODY_SENTINEL"
EMPTY = "E: " + EMPTY_MARKER + "\n"  # marker on the header, no body after it
FAT_BODY = "x" * 2000
FAT = "F:\n" + FAT_BODY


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


@pytest.mark.parametrize("text", [
    "[tab 1] [X]",     # no separator at all
    "[tab 1] [X]\n",   # separator, but an empty body
    "",
])
def test_section_without_a_body_is_unchanged(text: str) -> None:
    """The early return preserves the section verbatim."""
    assert _compact_tab_section(text) == text


def test_section_with_a_body_is_shortened_without_keeping_the_body() -> None:
    """Control: a real body folds to the header and one bounded preview line."""
    text = HEADER + "\n  " + "b" * 2000
    compacted = _compact_tab_section(text)
    assert compacted != text
    assert compacted.startswith(HEADER + "\n")
    assert compacted.count("\n") == 1
    assert "b" * (_COMPACT_PREVIEW_CHARS + 1) not in compacted
    assert len(compacted) < len(HEADER) + _COMPACT_PREVIEW_CHARS + 60


class _BoundaryHandler(AppHandler):
    """An empty-bodied interface and a fat multi-line one, by tab label."""

    def generate_interface(self, params, tab_label=None) -> str:
        return EMPTY if tab_label == "Empty" else FAT


def test_empty_body_tab_survives_a_budget_that_compacts_its_neighbour() -> None:
    """Only the fat tab is collapsed; the empty-body section stays whole."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            mgr.register_handler(APP, _BoundaryHandler())
            empty_id, _ = mgr.open_app(aid, APP, tab_label="Empty", params={})
            fat_id, _ = mgr.open_app(aid, APP, tab_label="Fat", params={})
            stored = {t.id: t.interface_text for t in mgr.list_open_apps(aid)}

            mgr.context_char_budget = 10 ** 9
            generous = len(mgr.get_agent_context(aid))
            mgr.context_char_budget = generous - 1900  # needs one fat body hidden
            ctx = mgr.get_agent_context(aid)

            assert FAT_BODY not in ctx     # fat multi-line tab was collapsed
            assert EMPTY_MARKER in ctx     # empty body had nothing to drop
            assert mgr.get_open_app(empty_id, agent_id=aid).interface_text == stored[empty_id]
            assert mgr.get_open_app(fat_id, agent_id=aid).interface_text == stored[fat_id]
        finally:
            stop_services(services)
