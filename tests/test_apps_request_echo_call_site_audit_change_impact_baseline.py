"""Uncapped model-supplied request echoes in call_site_audit / change_impact (#295).

Both ``generate_*_interface`` functions embed the model-supplied ``paths`` value
straight into ``request_lines`` and hand the result to ``build_interface`` with
no final ``truncate_lines`` guard — unlike their sibling scanners ``code_scan``
and ``code_gate``. Because state is tabs and not a transcript, that one
oversized line is re-sent to the model on every context rebuild; the global char
budget (#041) only collapses a tab whole, so the oversized request becomes
unobservable precisely when it is largest. ``call_site_audit`` also persists the
raw value into tab params via ``_update_tabs``.

Observation smokes: structural only (a long sentinel survives into the rendered
interface byte-for-byte and the interface grows with it), never interface
wording. The uncapped echo is pinned as a KNOWN BASELINE so a fix that caps the
rendered request line flips these assertions.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from log_service import DbLogHandler

LONG_PATHS = "P" * 5000
SHORT_PATHS = "core, apps"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _render_paths(services, aid, app_id) -> dict[str, str]:
    """Open one tab per value with ``paths`` in params and render each one."""
    install_app(services, aid, app_id)
    mgr = services["app_tab_mgr"]
    out = {}
    for label, value in (("short", SHORT_PATHS), ("long", LONG_PATHS)):
        tab_id, _ = mgr.open_app(aid, app_id, tab_label=label, params={"paths": value})
        out[label] = mgr.refresh_interface(tab_id, agent_id=aid) or ""
    return out


def test_call_site_audit_paths_echo_is_rendered_uncapped() -> None:
    """KNOWN BASELINE (#295): a 5000-char ``paths`` reaches the tab verbatim."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            rendered = _render_paths(services, aid, "call_site_audit")

            assert SHORT_PATHS in rendered["short"]
            assert LONG_PATHS in rendered["long"]
            assert len(rendered["long"]) > len(rendered["short"]) + 4000
        finally:
            stop_services(services)


def test_change_impact_paths_echo_is_rendered_uncapped() -> None:
    """KNOWN BASELINE (#295): the same unbounded echo on the second scanner."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            rendered = _render_paths(services, aid, "change_impact")

            assert SHORT_PATHS in rendered["short"]
            assert LONG_PATHS in rendered["long"]
            assert len(rendered["long"]) > len(rendered["short"]) + 4000
        finally:
            stop_services(services)
