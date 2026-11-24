"""AppTabManager system-tab setup and bulk-refresh smokes.

The sibling tab files cover open/close, param writes, lifecycle and ownership.
Two helpers had no direct smoke: ``ensure_persistent_tabs`` (which creates the
persistent system tabs and applies visibility flags) and ``refresh_interfaces``
(the bulk wrapper that updates caller-supplied records in place).

Observations are state only: which tab ids exist, stored params, and whether a
render is non-empty and cache-consistent — never interface wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from log_service import DbLogHandler

APP = "list_directory"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see sibling files)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def test_ensure_persistent_tabs_creates_once_and_honours_flags() -> None:
    """Flags decide which system tabs exist; repeats reuse them, not duplicate."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]

            def persistent() -> dict[str, str]:
                return {
                    t.app_id: t.id
                    for t in mgr.list_open_apps(aid) if t.is_persistent
                }

            mgr.ensure_persistent_tabs(
                aid, max_past_actions=7, show_context_window=True,
                show_notes=False, show_diary=False, show_time=False,
            )
            first = persistent()
            assert set(first) == {"__list_apps__", "__past_actions__", "__context_window__"}

            mgr.ensure_persistent_tabs(
                aid, max_past_actions=7, show_context_window=True,
                show_notes=False, show_diary=False, show_time=False,
            )
            assert persistent() == first  # idempotent: same ids, no duplicates

            past = next(t for t in mgr.list_open_apps(aid)
                        if t.app_id == "__past_actions__")
            assert json.loads(past.params)["max_past_actions"] == 7

            # Re-enabling hidden flags adds the rest and refreshes the cap.
            mgr.ensure_persistent_tabs(
                aid, max_past_actions=9, show_context_window=True,
                show_notes=True, show_diary=True, show_time=True,
            )
            assert set(persistent()) == set(mgr._SYSTEM_PERSISTENT_APPS)
            past = next(t for t in mgr.list_open_apps(aid)
                        if t.app_id == "__past_actions__")
            assert json.loads(past.params)["max_past_actions"] == 9
        finally:
            stop_services(services)


def test_refresh_interfaces_updates_passed_records_and_storage() -> None:
    """Bulk refresh fills the passed records without changing tab params."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            ephemeral, _ = mgr.open_app(
                aid, APP, tab_label="E", params={"path": str(tmp)})
            durable, _ = mgr.open_app(
                aid, APP, tab_label="P", params={"path": str(tmp)},
                is_persistent=True,
            )
            records = [mgr.get_open_app(ephemeral, agent_id=aid),
                       mgr.get_open_app(durable, agent_id=aid)]
            params_before = [r.params for r in records]

            mgr.refresh_interfaces(aid, records=records)

            assert all(r.interface_text for r in records)
            assert [r.params for r in records] == params_before
            for rec in records:
                assert rec.interface_text == mgr.refresh_interface(
                    rec.id, agent_id=aid)  # cache-consistent with a direct call
            stored = mgr.get_open_app(durable, agent_id=aid)
            assert stored.interface_text == next(
                r.interface_text for r in records if r.id == durable)
        finally:
            stop_services(services)
