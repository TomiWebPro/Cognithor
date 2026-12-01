"""Window build: the token count reflects the encoder actually in use.

``get_agent_context`` reports the fixed point of "tokens of the assembled
context rendered with this count". The count goes through ``_count_tokens``:
a real encoder when tiktoken is importable, otherwise the ``len(text) // 4``
fallback. A human running either configuration must still see a
``__context_window__`` count that includes its own rendered section, so these
smokes pin the branch selection explicitly (the machine may have tiktoken).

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
    """Control: with no usable encoder the same world uses len(text)//4."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            monkeypatch.setattr(app_manager, "_TIKTOKEN_ENCODING", None)
            monkeypatch.setattr(app_manager, "_TIKTOKEN_AVAILABLE", False)
            ctx = _build(services, aid)
            used = _stored_used(services, aid)
            assert used > 0
            assert used == len(ctx) // 4
        finally:
            stop_services(services)
