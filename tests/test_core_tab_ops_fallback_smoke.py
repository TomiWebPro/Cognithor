"""core/app/app_manager.py tab-op smokes for two unobserved interface paths.

When no handler is registered for an installed app, ``_generate_interface``
falls back to a registry-derived interface — yet an ephemeral tab must still
carry a copyable ``{close_tab:...}`` affordance, while a persistent tab must
not. Separately, refreshing an ephemeral tab renders text on demand but must
never rewrite the durable ``interface_text``/``updated_at`` row (issue #075).

Observations are stored row fields and the presence/absence of the tab's own
close affordance — never the wording of the rendered interface.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from log_service import DbLogHandler

APP = "file_search"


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


def test_fallback_ephemeral_tab_keeps_close_affordance() -> None:
    """A registry-fallback ephemeral tab still exposes its own close tab id."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            saved = mgr._handlers.pop(APP, None)
            try:
                tab_id, interface = mgr.open_app(
                    aid, APP, tab_label="fallback", params={},
                )
                assert f'{{close_tab:"{tab_id}"}}' in interface

                # A persistent fallback tab must not carry the ephemeral token.
                pid, pinterface = mgr.open_app(
                    aid, APP, tab_label="persist", params={}, is_persistent=True,
                )
                assert f'{{close_tab:"{pid}"}}' not in pinterface
            finally:
                if saved is not None:
                    mgr._handlers[APP] = saved
        finally:
            stop_services(services)


def test_ephemeral_refresh_does_not_touch_durable_row() -> None:
    """refresh_interface renders on demand but leaves the stored row unchanged."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(aid, APP, tab_label="eph", params={})

            before = mgr.get_open_app(tab_id)
            assert before.interface_text is None
            before_updated = before.updated_at

            # Drop the render cache so refresh must regenerate the interface.
            mgr._interface_cache.pop(tab_id, None)
            rendered = mgr.refresh_interface(tab_id)
            assert rendered

            after = mgr.get_open_app(tab_id)
            assert after.interface_text is None
            assert after.updated_at == before_updated
        finally:
            stop_services(services)
