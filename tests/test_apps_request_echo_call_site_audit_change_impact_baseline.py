"""Request echoes in call_site_audit / change_impact are bounded (#295).

Both ``generate_*_interface`` functions put the model-supplied ``paths`` value
into ``request_lines``. Because state is tabs and not a transcript, that line
is re-sent on every context rebuild, so it must be capped; the full value stays
in tab params. The file keeps its original name.

Structural only (the start of a long sentinel is shown, the rest is not),
never interface wording.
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


def test_call_site_audit_paths_echo_is_rendered_capped() -> None:
    """#295: a 5000-char ``paths`` is cut in the tab."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            rendered = _render_paths(services, aid, "call_site_audit")

            assert SHORT_PATHS in rendered["short"]
            assert LONG_PATHS[:100] in rendered["long"]
            assert LONG_PATHS[:201] not in rendered["long"]
            assert len(rendered["long"]) < len(rendered["short"]) + 600
        finally:
            stop_services(services)


def test_change_impact_paths_echo_is_rendered_capped() -> None:
    """#295: the same cap on the second scanner."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            rendered = _render_paths(services, aid, "change_impact")

            assert SHORT_PATHS in rendered["short"]
            assert LONG_PATHS[:100] in rendered["long"]
            assert LONG_PATHS[:201] not in rendered["long"]
            assert len(rendered["long"]) < len(rendered["short"]) + 600
        finally:
            stop_services(services)
