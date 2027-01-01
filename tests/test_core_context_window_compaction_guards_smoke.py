"""Window build: two compaction guards the sibling context smokes do not pin.

``AppTabManager._apply_context_budget`` (core/app/app_manager.py:806-830) does
three things that wording-based tests cannot verify: it never compacts a
persistent tab's assembled body, it breaks equal-size ties by oldest
``opened_at``, and it never edits stored ``interface_text``. This file observes
those three contracts on the returned context and on stored tab text only.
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
BODY = "x" * BODY_LEN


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


class _SizedHandler(AppHandler):
    """Render a sized, label-bearing body so assembled sections are identifiable."""

    def generate_interface(self, params, tab_label=None) -> str:
        return f"[BIG:{tab_label}]\n" + "x" * int(params.get("n", 0))


def _setup(services: dict, agent_id: str):
    install_app(services, agent_id, APP)
    services["app_tab_mgr"].register_handler(APP, _SizedHandler())


def _section(ctx: str, label: str) -> str:
    """Slice one labelled section out of the assembled context."""
    start = ctx.index(f"[BIG:{label}]")
    rest = ctx[start:]
    next_marker = rest.find("[BIG:", len(label) + 6)
    end = next_marker if next_marker != -1 else BODY_LEN + 200
    return rest[:end]


def _budget_for_one_compaction(mgr, agent_id: str) -> None:
    """Choose a budget that needs exactly one fat body collapsed."""
    mgr.context_char_budget = 10 ** 9
    generous_len = len(mgr.get_agent_context(agent_id))
    # A compacted section keeps its marker and a 200-char preview, so one
    # collapsed body saves a little less than its full length.
    mgr.context_char_budget = generous_len - (BODY_LEN - 400)


def test_persistent_fat_tab_body_survives_compaction() -> None:
    """Persistent bodies are never collapsed; storage is never rewritten."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            _setup(services, aid)
            mgr.open_app(aid, APP, tab_label="Ephemeral", params={"n": BODY_LEN})
            pers, _ = mgr.open_app(
                aid, APP, tab_label="Persist", params={"n": BODY_LEN},
                is_persistent=True,
            )
            stored_before = {
                t.id: t.interface_text for t in mgr.list_open_apps(aid)
            }

            _budget_for_one_compaction(mgr, aid)
            ctx = mgr.get_agent_context(aid)

            assert "[compacted:" in ctx
            assert BODY not in _section(ctx, "Ephemeral")  # ephemeral was collapsed
            assert BODY in _section(ctx, "Persist")        # persistent body intact
            assert mgr.get_open_app(pers, agent_id=aid).interface_text == stored_before[pers]
        finally:
            stop_services(services)


def test_equal_size_tie_compacts_oldest_tab_first() -> None:
    """Equal-size ephemeral bodies tie-break on oldest ``opened_at``."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            _setup(services, aid)
            old, _ = mgr.open_app(aid, APP, tab_label="Old", params={"n": BODY_LEN})
            mgr.open_app(aid, APP, tab_label="New", params={"n": BODY_LEN})
            # Deterministic tie-break: force the "Old" tab's opened_at earlier.
            mgr._svc.execute(
                "UPDATE agent_open_apps SET opened_at = ? WHERE id = ?",
                ("2000-01-01T00:00:00+00:00", old),
            )

            _budget_for_one_compaction(mgr, aid)
            ctx = mgr.get_agent_context(aid)

            assert "[compacted:" in ctx
            assert BODY not in _section(ctx, "Old")
            assert BODY in _section(ctx, "New")
        finally:
            stop_services(services)
