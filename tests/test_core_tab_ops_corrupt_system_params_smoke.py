"""core/app/app_manager.py tab ops + window build: corrupt system-tab params.

The persistent-tab repair in ``ensure_persistent_tabs`` (app_manager.py:863-899)
has an ``except (JSONDecodeError, TypeError): stored = {}`` branch. Sibling
window-build smokes repair a stale but *valid* owner value, so a legacy row
whose ``params`` are not JSON at all never reaches that branch. A human can
still hit it: a half-written tab row from an older session must not abort the
next rebuilt world.

Observations are state we set — stored params, persistence flags, updated_at
and that a context was still assembled — never interface wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from log_service import DbLogHandler

BROKEN = "{not-json"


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


def _context(services: dict, aid: str) -> str:
    return services["app_tab_mgr"].get_agent_context(
        aid, notes_manager=services["notes_manager"],
        max_past_actions=7, agent_can_change_max_past_actions=True,
        show_context_window=True, context_window=512,
    )


def _system_tab(services: dict, aid: str, app_id: str):
    tabs = [t for t in services["app_tab_mgr"].list_open_apps(aid)
            if t.app_id == app_id]
    assert len(tabs) == 1
    return tabs[0]


def _corrupt(services: dict, tab_id: str) -> None:
    services["svc"].execute(
        "UPDATE agent_open_apps SET params = ? WHERE id = ?", (BROKEN, tab_id))


def _stored(services: dict, tab_id: str) -> tuple:
    row = services["svc"].query_one(
        "SELECT params, is_persistent, updated_at FROM agent_open_apps WHERE id = ?",
        (tab_id,),
    )
    assert row is not None
    return (json.loads(row["params"]), int(row["is_persistent"]), row["updated_at"])


@pytest.mark.parametrize("app_id", [
    "__list_apps__", "__notes__", "__diary__", "__time__",
])
def test_corrupt_owner_params_are_repaired_without_aborting_build(app_id: str) -> None:
    """An unparsable params blob is replaced with the trusted agent id."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _context(services, aid)  # create the persistent system tabs
            tab = _system_tab(services, aid, app_id)
            _corrupt(services, tab.id)

            ctx = _context(services, aid)
            params, persistent, stamp = _stored(services, tab.id)
            assert params == {"agent_id": aid}
            assert persistent == 1
            assert len(ctx) > 0

            # A second identical build is a compare-before-write no-op.
            assert _context(services, aid)
            assert _stored(services, tab.id) == (params, persistent, stamp)
        finally:
            stop_services(services)


def test_corrupt_past_actions_params_repair_the_live_cap_and_flags() -> None:
    """The cap/permission tab recovers both values from an unparsable row."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _context(services, aid)
            tab = _system_tab(services, aid, "__past_actions__")
            _corrupt(services, tab.id)

            ctx = _context(services, aid)
            params, persistent, stamp = _stored(services, tab.id)
            assert params == {"max_past_actions": 7,
                              "agent_can_change_max_past_actions": True}
            assert persistent == 1
            assert len(ctx) > 0

            assert _context(services, aid)
            assert _stored(services, tab.id) == (params, persistent, stamp)
        finally:
            stop_services(services)


def test_corrupt_context_window_params_do_not_abort_the_build() -> None:
    """A broken CW row re-converges on the configured budget idempotently."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _context(services, aid)
            tab = _system_tab(services, aid, "__context_window__")
            _corrupt(services, tab.id)

            ctx = _context(services, aid)
            params, persistent, stamp = _stored(services, tab.id)
            assert params["max_tokens"] == 512
            assert persistent == 1
            assert len(ctx) > 0

            assert _context(services, aid)
            assert _stored(services, tab.id) == (params, persistent, stamp)
        finally:
            stop_services(services)
