"""Smoke: the fresh [Alarm Ringing!] banner bounds long messages.

VISION.md calls wasted tokens "the enemy": the ringing banner is prepended to
every turn's prompt and saved context, so it needs its own cap on top of the
500-char command clamp. The 80-char fresh-message cut and the legacy
``previous``-dict reminder path (both in core/time/alarm_service.py) have no
test anywhere in the suite. Pin them here as structure, not wording: the shown
message length, the shown id count and which ids are hidden.
"""

from __future__ import annotations

import logging
import re
import tempfile
import uuid
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.time.alarm_service import (
    ALARM_MSG_CAP,
    build_alarm_notification,
    collect_alarm_notification,
)
from log_service import DbLogHandler

_DUE = "2000-01-01T00:00:00+00:00"
_ID_RE = re.compile(r"\b[a-f0-9]{8}\b")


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


def _insert_alarm(services: dict, aid: str, message: str, *, triggered: int = 0) -> str:
    """Insert an alarm row directly so firing does not depend on wall-clock time."""
    alarm_id = uuid.uuid4().hex[:8]
    services["svc"].execute(
        "INSERT INTO agent_alarms "
        "(id, agent_id, alarm_time, time_type, message, triggered, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (alarm_id, aid, _DUE, "agent", message, triggered, _DUE),
    )
    return alarm_id


def _fresh_message_body(banner: str) -> str:
    lines = [line for line in banner.splitlines() if "(id=" in line]
    assert len(lines) == 1
    return lines[0].strip().split(" (id=")[0]


def test_fresh_ringing_banner_truncates_long_message() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            alarm_id = _insert_alarm(services, aid, "z" * 500)
            banner = collect_alarm_notification(services["alarm_svc"], aid)

            assert "[Alarm Ringing!]" in banner
            body = _fresh_message_body(banner)
            assert body.endswith("…")
            assert body[:-1] == "z" * ALARM_MSG_CAP
            assert len(body) == ALARM_MSG_CAP + 1
            # The id stays observable even though the message is cut.
            assert alarm_id in banner
        finally:
            stop_services(services)


def test_previous_reminder_shows_only_three_ids() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            ids = [_insert_alarm(services, aid, f"waiting-{i}", triggered=1)
                   for i in range(5)]
            banner = collect_alarm_notification(services["alarm_svc"], aid)

            shown = _ID_RE.findall(banner)
            assert len(shown) == 3
            hidden = set(ids) - set(shown)
            assert len(hidden) == 2
            assert all(hid not in banner for hid in hidden)

            # The same bound holds for the legacy list-of-dicts direct caller.
            legacy = build_alarm_notification([], [{"id": i} for i in ids])
            assert set(_ID_RE.findall(legacy)) == set(shown)
        finally:
            stop_services(services)
