"""Tab ops: a one-line handler interface still carries the close affordance.

``_generate_interface`` (core/app/app_manager.py:575-581) appends the copyable
``{close_tab:...}`` token on the same line when a handler renders no newline;
with a newline it inserts the token after the header instead. The sibling tab
smokes pin the multi-line/fallback variants and the *assembly* of a single-line
section, but never observe the appended token on a real ephemeral tab — the
only way a human can close a tab whose whole interface is one line.

Observations are the affordance token, the ephemeral/persistent storage split
and the tab row after driving that token through ``_dispatch`` — never the
wording the handler emits.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.app.app_manager import AppHandler
from log_service import DbLogHandler

APP = "list_directory"
BODY = "ONE-LINE-BODY"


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


class _OneLineHandler(AppHandler):
    """Render one line only, so the close token has to be appended to it."""

    def generate_interface(self, params, tab_label=None) -> str:
        return BODY


def _setup(services: dict, aid: str) -> None:
    install_app(services, aid, APP)
    services["app_tab_mgr"].register_handler(APP, _OneLineHandler())


def _row(services: dict, aid: str, tab_id: str):
    return services["app_tab_mgr"].get_open_app(tab_id, agent_id=aid)


def test_single_line_ephemeral_tab_gets_copyable_close_token() -> None:
    """An ephemeral one-line tab offers a close token; a persistent one does not."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            mgr = services["app_tab_mgr"]
            eph, eph_iface = mgr.open_app(aid, APP, tab_label="one")
            per, per_iface = mgr.open_app(aid, APP, tab_label="two", is_persistent=True)

            eph_token = f'{{close_tab:"{eph}"}}'
            assert eph_token in eph_iface
            assert "\n" not in eph_iface          # appended, not inserted after a header
            assert f'{{close_tab:"{per}"}}' not in per_iface
            # Ephemeral text lives in the render cache only (issue #075).
            assert _row(services, aid, eph).interface_text is None
            assert _row(services, aid, per).interface_text == per_iface

            # A same-turn refresh reuses the cached text, token included.
            assert mgr.refresh_interface(eph, agent_id=aid) == eph_iface
            assert eph_token in mgr.get_agent_context(aid)
            assert mgr.refresh_interface(per, agent_id=aid) == per_iface
        finally:
            stop_services(services)


def test_close_token_from_single_line_tab_closes_only_that_tab() -> None:
    """Driving the rendered token through _dispatch removes the right tab."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            mgr = services["app_tab_mgr"]
            first, iface = mgr.open_app(aid, APP, tab_label="first")
            second, _ = mgr.open_app(aid, APP, tab_label="second")
            assert f'{{close_tab:"{first}"}}' in iface

            dispatch(services, aid, {"command": "close", "tab_id": first})

            assert _row(services, aid, first) is None
            assert _row(services, aid, second) is not None
        finally:
            stop_services(services)
