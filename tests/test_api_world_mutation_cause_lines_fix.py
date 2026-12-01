"""Out-of-band REST mutations leave one bounded cause row (#320/#332/#334/#335/#486/#489/#492/#514).

Each mutating route funnels through the shared writer in
``api_service/world_audit.py`` instead of changing the world silently. The
rows are compact (ids/flags only, never content bodies) and replayable-command
support remains the documented remainder.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
import types
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from log_service import DbLogHandler


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _run(fn, **kwargs):
    return asyncio.run(fn(**kwargs))


def _cause_rows(services, aid, app_id=None):
    rows = services["past_actions_svc"].get_recent_actions(aid, 50)
    if app_id is not None:
        rows = [r for r in rows if r.app_id == app_id]
    return rows


def test_notes_diary_alarm_routes_record_cause_rows() -> None:
    """#320: the three memory-tier routers each leave one compact row."""
    from api_service.routers import notes_router, diary_router, alarms_router

    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            kw = {"past_actions_svc": services["past_actions_svc"],
                  "time_svc": services["time_svc"]}
            _run(notes_router.create_note, agent_id=aid,
                 payload={"title": "t", "content": "c"},
                 notes_manager=services["notes_manager"],
                 agent_mgr=services["agent_mgr"], _="t", **kw)
            _run(diary_router.append_diary, agent_id=aid,
                 payload={"content": "d"},
                 diary_svc=services["diary_svc"],
                 agent_mgr=services["agent_mgr"],
                 time_svc=services["time_svc"],
                 past_actions_svc=services["past_actions_svc"], _="t")
            _run(alarms_router.create_alarm, agent_id=aid,
                 payload={"time": "2099-01-01T00:00:00+00:00", "message": "m"},
                 alarm_svc=services["alarm_svc"],
                 agent_mgr=services["agent_mgr"], _="t", **kw)
            rows = _cause_rows(services, aid)
            assert len(rows) == 3
            assert {r.app_id for r in rows} == {"__notes__", "__diary__", "__time__"}
            # Bounded: no content bodies leak into the audit tier.
            blob = " ".join(r.content or "" for r in rows)
            assert "via-rest" not in blob and '"content": "c"' not in blob
        finally:
            stop_services(services)


def test_per_agent_app_routes_record_cause_rows() -> None:
    """#486: install/enable/disable/config each leave one __list_apps__ row."""
    from api_service.routers import apps_router
    from app_check import install_app

    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "list_directory")
            kw = {"agent_app_mgr": services["agent_app_mgr"],
                  "past_actions_svc": services["past_actions_svc"],
                  "time_svc": services["time_svc"]}
            _run(apps_router.disable_app, agent_id=aid, app_id="list_directory",
                 _="t", **kw)
            _run(apps_router.enable_app, agent_id=aid, app_id="list_directory",
                 _="t", **kw)
            _run(apps_router.set_app_config, agent_id=aid, app_id="list_directory",
                 payload={"config": {"k": 1}}, _="t", **kw)
            rows = _cause_rows(services, aid, "__list_apps__")
            assert [r.summary for r in rows]
            assert len(rows) == 3
        finally:
            stop_services(services)


def test_agent_update_and_delete_record_and_cascade() -> None:
    """#335/#489/#514: flag writes record; delete removes the whole world."""
    from api_service.routers import agents_router

    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            kw = {"agent_mgr": services["agent_mgr"],
                  "past_actions_svc": services["past_actions_svc"],
                  "time_svc": services["time_svc"]}
            out = _run(agents_router.update_agent, agent_id=aid,
                       payload={"status": "paused"}, _="t", **kw)
            assert out["status"] == "paused"
            rows = _cause_rows(services, aid)
            assert len(rows) == 1

            # Seed world state, then delete through the route.
            services["notes_manager"].create_note(aid, "T", "b", 3)
            services["alarm_svc"].set_alarm(
                aid, "2099-01-01T00:00:00+00:00", message="m")
            req = types.SimpleNamespace(app=types.SimpleNamespace(state=types.SimpleNamespace(
                past_actions_svc=services["past_actions_svc"],
                time_svc=services["time_svc"],
                agent_app_mgr=services["agent_app_mgr"],
            )))
            out = _run(agents_router.delete_agent, agent_id=aid,
                       agent_mgr=services["agent_mgr"], request=req, _="t")
            assert out == {"deleted": True}
            svc = services["svc"]
            existing = {r["name"] for r in
                        svc.query("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in ("agent_notes", "agent_alarms", "agent_open_apps",
                          "agent_app_records", "agent_apps", "past_actions",
                          "agent_diary"):
                if table not in existing:
                    continue  # tier table lazily created; nothing to orphan
                assert svc.query(
                    f"SELECT id FROM {table} WHERE agent_id = ?",
                    (aid,)) == [], table
            assert services["agent_mgr"].get_agent(aid) is None
        finally:
            stop_services(services)


def test_register_app_rejects_phantom_capability() -> None:
    """#330: a DB-only app with no handler on disk is rejected."""
    from fastapi import HTTPException

    from api_service.routers import apps_router

    with tempfile.TemporaryDirectory() as tmp:
        services, _aid = make_services(Path(tmp))
        try:
            with pytest.raises(HTTPException) as exc:
                _run(apps_router.register_app,
                     payload={"name": "Phantom", "app_id": "phantom_xyz"},
                     app_registry=services["app_registry"], _="t")
            assert exc.value.status_code == 422
            assert services["app_registry"].get_app("phantom_xyz") is None
        finally:
            stop_services(services)
