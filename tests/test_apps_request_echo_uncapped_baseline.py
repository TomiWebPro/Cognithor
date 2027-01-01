"""Model-supplied request echoes in app tabs are bounded (#274).

A model can open a tab with an oversized request field (e.g.
``{"query": "AAAA...."}``). The whole string is persisted into
``agent_open_apps.params`` for ``execute``, but because state is tabs and not a
transcript, the rendered request line must be capped: it is re-sent on every
context rebuild. The file keeps its original name.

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

LONG_VALUE = "Q" * 5000
SHORT_VALUE = "brief"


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


def _render_param(services, aid, app_id, key) -> dict[str, str]:
    """Open one tab per value with the request field in params and render it."""
    install_app(services, aid, app_id)
    mgr = services["app_tab_mgr"]
    out = {}
    for label, value in (("short", SHORT_VALUE), ("long", LONG_VALUE)):
        tab_id, _ = mgr.open_app(aid, app_id, tab_label=label, params={key: value})
        out[label] = mgr.refresh_interface(tab_id, agent_id=aid) or ""
    return out


def test_web_search_query_echo_is_rendered_capped() -> None:
    """#274: a 5000-char query is cut in the tab."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            rendered = _render_param(services, aid, "web_search", "query")

            assert SHORT_VALUE in rendered["short"]
            assert LONG_VALUE[:100] in rendered["long"]
            assert LONG_VALUE[:201] not in rendered["long"]
            assert len(rendered["long"]) < len(rendered["short"]) + 600
        finally:
            stop_services(services)


def test_list_directory_path_echo_is_rendered_capped() -> None:
    """#274: the same cap on a second app."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            rendered = _render_param(services, aid, "list_directory", "path")

            assert SHORT_VALUE in rendered["short"]
            assert LONG_VALUE[:100] in rendered["long"]
            assert LONG_VALUE[:201] not in rendered["long"]
            assert len(rendered["long"]) < len(rendered["short"]) + 600
        finally:
            stop_services(services)
