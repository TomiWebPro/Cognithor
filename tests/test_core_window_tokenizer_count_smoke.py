"""Window build: the real-tokenizer branch counts the fully assembled context.

``get_agent_context`` (core/app/app_manager.py:1225-1238) has two accounting
paths: the deployed no-tiktoken fallback iterates on ``len(text) // 4``, while
an installed encoder takes a two-pass ``_count_tokens`` route. This checkout
has no tiktoken, so every sibling smoke exercises only the fallback; the
encoder branch is never observed. A human running with tiktoken must still see
a ``__context_window__`` count that includes its own rendered section.

Observations are stored numeric params and the length of the returned context
— never the wording of the tab interface.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

import core.app.app_manager as app_manager
from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandler
from log_service import DbLogHandler

APP = "list_directory"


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


class _FakeEncoder:
    """Deterministic stand-in: one 'token' per character, like the fallback's unit."""

    def encode(self, text: str) -> list[str]:
        return list(text)


class _FatHandler(AppHandler):
    def generate_interface(self, params, tab_label=None) -> str:
        return "HEADER\n" + "x" * 3000


def _setup(services: dict, aid: str) -> None:
    install_app(services, aid, APP)
    services["app_tab_mgr"].register_handler(APP, _FatHandler())
    services["app_tab_mgr"].open_app(aid, APP, tab_label="fat")


def _build(services: dict, aid: str) -> str:
    return services["app_tab_mgr"].get_agent_context(
        aid, show_context_window=True, context_window=100_000,
    )


def _stored_used(services: dict, aid: str) -> int:
    cw = [t for t in services["app_tab_mgr"].list_open_apps(aid)
          if t.app_id == "__context_window__"]
    assert len(cw) == 1
    return json.loads(cw[0].params)["used_tokens"]


def test_encoder_branch_counts_whole_assembly_and_is_idempotent(monkeypatch) -> None:
    """With an encoder, the stored count equals the returned context length."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            with monkeypatch.context() as patch:
                patch.setattr(app_manager, "_TIKTOKEN_ENCODING", _FakeEncoder())
                ctx = _build(services, aid)
                used = _stored_used(services, aid)
                again = _build(services, aid)
                assert _stored_used(services, aid) == used
            assert used > 0
            assert used == len(ctx) == len(again)
        finally:
            stop_services(services)


def test_fallback_branch_still_counts_a_quarter_of_the_assembly(monkeypatch) -> None:
    """Control: without an encoder the same world uses the length/4 fallback."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            monkeypatch.setattr(app_manager, "_TIKTOKEN_ENCODING", None)
            ctx = _build(services, aid)
            used = _stored_used(services, aid)
            assert used > 0
            assert used == len(ctx) // 4
        finally:
            stop_services(services)
