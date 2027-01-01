"""Window build: compaction leaves a single-line fat tab untouched.

Sibling smokes cover ``_compact_tab_section`` with multi-line bodies. That
helper splits a section into header and body on the first newline and returns
the text unchanged when there is no newline or no body (app_manager.py:66-68).
An ephemeral tab whose whole interface is one long line therefore has nothing
droppable: even under a tight ``context_char_budget`` it must keep its full
body, while a same-size multi-line tab beside it is compacted. Stored
``interface_text`` is a DB write and must not change for either tab.

Observations are the marker we injected, the exact bodies we generated and
stored tab text — never the wording of the compaction marker or a header.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandler
from log_service import DbLogHandler

APP = "list_directory"
BODY_LEN = 3000
ONE_LINE = "Q:" + "q" * BODY_LEN
MULTI_LINE = "M:\n" + "x" * BODY_LEN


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


class _LineHandler(AppHandler):
    """One single-line body, one multi-line body, selected by tab label."""

    def generate_interface(self, params, tab_label=None) -> str:
        return ONE_LINE if tab_label == "OneLine" else MULTI_LINE


def _setup(services: dict, agent_id: str) -> None:
    install_app(services, agent_id, APP)
    services["app_tab_mgr"].register_handler(APP, _LineHandler())


def _tight_budget(mgr, agent_id: str) -> None:
    """Choose a budget that needs roughly one fat body collapsed."""
    mgr.context_char_budget = 10 ** 9
    generous_len = len(mgr.get_agent_context(agent_id))
    # A compacted section keeps its marker and a 200-char preview, so one
    # collapsed body saves a little less than its full length.
    mgr.context_char_budget = generous_len - (BODY_LEN - 400)


def test_single_line_body_survives_a_tight_budget() -> None:
    """The one-line tab keeps its body while the multi-line tab is compacted."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            _setup(services, aid)
            one, _ = mgr.open_app(aid, APP, tab_label="OneLine", params={})
            multi, _ = mgr.open_app(aid, APP, tab_label="MultiLine", params={})
            stored = {t.id: t.interface_text for t in mgr.list_open_apps(aid)}

            _tight_budget(mgr, aid)
            ctx = mgr.get_agent_context(aid)

            assert "[compacted:" in ctx  # the budget really was tight
            assert ONE_LINE in ctx       # no newline => nothing droppable
            assert "x" * BODY_LEN not in ctx  # multi-line tab was collapsed
            assert mgr.get_open_app(one, agent_id=aid).interface_text == stored[one]
            assert mgr.get_open_app(multi, agent_id=aid).interface_text == stored[multi]
        finally:
            stop_services(services)
