"""reminder / cron_job re-render full uncapped alarm messages every turn (#266).

A reminder is an ordinary ``agent_alarms`` row, so its message is already
rendered — bounded to 80 chars — in the always-open ``__time__`` tab (#114).
The ``reminder`` app then re-renders the identical message at full length in its
own tab, and ``cron_job`` does the same for a fired job's message. Neither
interface has a character cap; only the ``_MAX_INTERFACE_LINES`` line count is
bounded. Every context rebuild pays for the uncapped copy again, so a human
reading the rebuilt tabs cannot tell which copy is authoritative.

These are observation smokes: structural facts only (message presence, section
length and the absence/presence of a truncation marker), never rendered ids,
timestamps or wording. The bloat is pinned as a KNOWN BASELINE so a fix that
caps both message sites to the ``__time__`` preview flips these assertions.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.time.alarm_service import ALARM_MSG_CAP
from log_service import DbLogHandler

# _DEFAULT_MAX_MESSAGE = 300 in apps/reminder/handler.py, so set() stores this
# whole string; the app interface must then render all 300 chars uncapped.
LONG_MESSAGE = "M" * 300
SHORT_MESSAGE = "brief"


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


def _section(context: str, marker: str) -> str:
    """Return the rendered ``[tab N] ...`` block whose header contains marker."""
    lines = context.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("[tab ") and marker in line:
            block = [line]
            for nxt in lines[i + 1:]:
                if nxt.startswith("[tab "):
                    break
                block.append(nxt)
            return "\n".join(block)
    raise AssertionError(f"no tab section containing {marker!r} in context")


def test_reminder_tab_renders_the_uncapped_message_while_time_caps_it() -> None:
    """KNOWN BASELINE (#266): full message in reminder tab, 80-char copy in __time__."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "reminder")
            dispatch(services, aid, {
                "command": "open", "app_id": "reminder", "tab_label": "Longs",
            })
            set_results = dispatch(services, aid, {
                "command": "execute", "app_id": "reminder", "tab_label": "Longs",
                "action": {"action": "set", "in": "10m", "message": LONG_MESSAGE},
            })
            set_result = next(r["data"] for r in set_results
                              if r.get("command") == "execute")
            assert set_result["success"] is True
            # set() stores the full 300-char string; the bloat is in the render.
            assert set_result["message"] == LONG_MESSAGE

            # A list on the labeled tab stores the reminder rows into its params,
            # which is exactly what generate_interface reads on every rebuild.
            dispatch(services, aid, {
                "command": "execute", "app_id": "reminder", "tab_label": "Longs",
                "action": {"action": "list"},
            })
            context = services["app_tab_mgr"].get_agent_context(
                aid, notes_manager=services["notes_manager"])

            reminder_tab = _section(context, "[reminder] (Longs)")
            time_tab = _section(context, "[Time]")

            # The app tab carries the whole uncapped message, with no preview
            # marker; the authoritative __time__ tab holds only the capped copy.
            assert LONG_MESSAGE in reminder_tab
            assert "chars)" not in reminder_tab

            pending = [line for line in time_tab.splitlines()
                       if "[reminder]" in line and " | " in line]
            assert pending
            preview = pending[0].split(" | ")[1]
            assert len(preview) == ALARM_MSG_CAP + 1  # cap + ellipsis
            assert preview.endswith("…")
            assert LONG_MESSAGE not in time_tab
        finally:
            stop_services(services)


def test_cron_job_fired_message_is_rendered_uncapped() -> None:
    """KNOWN BASELINE (#266): a fired job's full message lands in the tab.

    Drive the same ``generate_cron_job_interface`` path the simulator uses by
    opening a tab whose params hold a fired result (what execute's _update_tabs
    stores), then read the rebuilt interface. Structural only: the whole long
    message is present and the interface grows with it, with no cap marker.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "cron_job")

            tab_ids = []
            interfaces = {}
            for label, message in (("brief", SHORT_MESSAGE),
                                   ("long", LONG_MESSAGE)):
                fired = {"name": "job", "message": message,
                         "fired_at": "now", "next_run": "later", "run_count": 1}
                tab_id, _ = services["app_tab_mgr"].open_app(
                    aid, "cron_job", tab_label=label,
                    params={"result": {"fired": [fired]}})
                tab_ids.append(tab_id)
                interfaces[label] = services["app_tab_mgr"].refresh_interface(
                    tab_id, agent_id=aid) or ""

            assert SHORT_MESSAGE in interfaces["brief"]
            assert LONG_MESSAGE in interfaces["long"]
            assert "chars)" not in interfaces["long"]
            # The long message makes a materially bigger interface: there is no
            # character cap, only a line-count bound.
            assert len(interfaces["long"]) > len(interfaces["brief"]) + 200
        finally:
            stop_services(services)
