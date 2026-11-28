"""refresh_interface re-queries each already-loaded tab every turn (#269).

``get_agent_context`` deliberately loads the tab set once
(``records = list_open_apps(agent_id)``) and hands those same records to
``refresh_interfaces(agent_id, records=records)``. The loop then discards each
record and calls ``refresh_interface(rec.id)``, whose first statement is a
fresh ``get_open_app()`` point SELECT. With N open tabs that is N redundant
SELECTs on the hottest path in the harness, paid even on a completely idle
turn — every field those queries re-fetch was already in the passed record.

Observation smoke: structural only (the number of point SELECTs issued for a
set of already-loaded records, and that those records are still rendered),
never interface wording. The redundant read is pinned as a KNOWN BASELINE so
a fix that threads ``record=rec`` through to ``refresh_interface`` (and skips
the query) flips the count.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from log_service import DbLogHandler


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


def test_refresh_interfaces_reloads_every_passed_record(monkeypatch) -> None:
    """KNOWN BASELINE (#269): one get_open_app() call per passed record.

    The records already carry id/app_id/tab_label/params/persistence/interface,
    which is everything refresh_interface needs, yet it re-fetches each one.
    A fix that reuses the passed record drops the count to zero and flips this.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            mgr = services["app_tab_mgr"]

            # Seed the persistent system-tab set through the normal context
            # path, then capture the records that path already loaded.
            mgr.get_agent_context(aid, notes_manager=services["notes_manager"])
            records = mgr.list_open_apps(aid)
            assert len(records) >= 3, "expected the persistent system tabs"

            calls: list[str] = []
            original = mgr.get_open_app

            def spy(tab_id, agent_id=None):
                calls.append(tab_id)
                return original(tab_id, agent_id=agent_id)

            monkeypatch.setattr(mgr, "get_open_app", spy)

            mgr.refresh_interfaces(aid, records=records)

            # Structural fact, not wording: a point SELECT was issued for
            # every record even though none of them needed re-loading.
            assert len(calls) == len(records), (len(calls), len(records))
            assert set(calls) == {rec.id for rec in records}
            # Control: the passed records are still rendered in place, so the
            # redundant read is pure overhead and not a behavior dependency.
            assert all(rec.interface_text is not None for rec in records)
        finally:
            stop_services(services)
