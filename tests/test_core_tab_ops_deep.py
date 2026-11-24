"""AppTabManager tab-ops smokes for gaps the sibling tab files leave open.

The existing tab smokes cover open -> execute -> close, bulk close, denied opens
and reserved-param stripping. These three close the remaining state gaps: the
compare-before-write no-op guard (#064/#020), owner scoping of tab reads/writes
(#027), and the set_tab_persistence <-> close_tab persistent guard.

Per the testing rules these are state observations (DB writes, stored params,
which tab survives), never assertions on rendered wording.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandler
from log_service import DbLogHandler

APP = "list_directory"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see sibling file)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


class _StaticHandler(AppHandler):
    """Deterministic interface so an unchanged re-render is truly a no-op."""

    def generate_interface(self, params, tab_label=None) -> str:
        return "[PROBE]\n" + str(params.get("body", ""))


def _updates_during(mgr, fn) -> list[str]:
    """Return the agent_open_apps UPDATE statements issued while ``fn`` runs."""
    svc = mgr._svc
    real_execute = svc.execute
    updates: list[str] = []

    def spy(sql, params=None):
        if sql.lstrip().upper().startswith("UPDATE AGENT_OPEN_APPS"):
            updates.append(sql.split()[1].upper())
        return real_execute(sql, params)

    svc.execute = spy
    try:
        fn()
    finally:
        svc.execute = real_execute
    return updates


def test_no_op_tab_writes_are_skipped() -> None:
    """Identical param merges and re-renders issue no DB UPDATE; a real change does."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            mgr.register_handler("__probe__", _StaticHandler())
            tab_id, _ = mgr.open_app(
                aid, "__probe__", tab_label="P",
                params={"body": "v1"}, is_persistent=True,
            )
            # Seed the stored interface and the render key before spying.
            mgr._interface_cache.pop(tab_id, None)
            mgr.refresh_interface(tab_id, agent_id=aid)

            def no_ops():
                mgr.update_tab_params(tab_id, {"body": "v1"}, agent_id=aid)
                mgr._interface_cache.pop(tab_id, None)
                mgr.refresh_interface(tab_id, agent_id=aid)
                mgr._interface_cache.pop(tab_id, None)
                mgr.refresh_interface(tab_id, agent_id=aid)

            assert _updates_during(mgr, no_ops) == []

            def real_change():
                mgr.update_tab_params(tab_id, {"body": "v2"}, agent_id=aid)

            assert len(_updates_during(mgr, real_change)) >= 1
        finally:
            stop_services(services)


def test_foreign_agent_cannot_read_or_update_tab() -> None:
    """A tab id owned by A is invisible and immutable to B (#027)."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            other = services["agent_mgr"].create_agent(name="tab-other").agent_id
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(
                aid, APP, tab_label="Mine", params={"path": str(tmp)},
            )
            before = mgr.get_open_app(tab_id, agent_id=aid)

            assert mgr.get_open_app(tab_id, agent_id=other) is None
            mgr.update_tab_params(
                tab_id, {"path": "/FORGED", "injected": True}, agent_id=other,
            )
            mgr.set_tab_persistence(tab_id, True, agent_id=other)

            after = mgr.get_open_app(tab_id, agent_id=aid)
            assert (after.params, after.updated_at) == (before.params, before.updated_at)
            assert after.is_persistent == before.is_persistent
        finally:
            stop_services(services)


def test_set_tab_persistence_guards_close() -> None:
    """A promoted tab cannot be closed until it is demoted back to ephemeral."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(
                aid, APP, tab_label="Promote", params={"path": str(tmp)},
            )

            mgr.set_tab_persistence(tab_id, True, agent_id=aid)
            with pytest.raises(ValueError):
                mgr.close_tab(tab_id, agent_id=aid)
            assert mgr.get_open_app(tab_id, agent_id=aid) is not None

            mgr.set_tab_persistence(tab_id, False, agent_id=aid)
            assert mgr.close_tab(tab_id, agent_id=aid) is True
            assert mgr.get_open_app(tab_id, agent_id=aid) is None
        finally:
            stop_services(services)
