"""A fresh labeled tab never inherits another tab's global state (#515/#530/#532/#537).

The converted stateful apps resolve working state as inline params, then own
tab, then the module-global map — the map being a fallback for tab-less calls
only. A fresh labeled tab must read empty even when the agent-global bucket
holds another tab's state.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from app_check import ROOT, install_app, make_services, stop_services
from apps._lib.state import load_tab_state
from log_service import DbLogHandler

GUARDED_APPS = [
    "change_brief", "field_extract", "provenance_check", "query_reformer",
    "relevance_score", "source_appraisal", "source_dedup", "source_diversity",
    "temporal_audit", "claim_audit", "search_pool", "source_compare",
]


def test_helper_skips_global_map_for_labeled_tabs() -> None:
    """The shared helper honors tab_authoritative for labeled reads."""
    smap = {("a1", "fresh"): {"foreign": True}, ("a1", ""): {"tabless": 1}}
    assert load_tab_state({"_tab_label": "fresh"}, None, "a1", "k", smap,
                           tab_label="fresh", app_id="x",
                           tab_authoritative=True) == {}
    assert load_tab_state({"_tab_label": "fresh"}, None, "a1", "k", smap,
                           tab_label="fresh", app_id="x") == {"foreign": True}
    assert load_tab_state({}, None, "a1", "k", smap,
                           app_id="x", tab_authoritative=True) == {"tabless": 1}


def test_all_converted_apps_carry_the_labeled_guard() -> None:
    """Every converted preamble skips the global map when a label is present."""
    missing = []
    for app_id in GUARDED_APPS:
        src = (ROOT / "apps" / app_id / "handler.py").read_text(encoding="utf-8")
        if "tab_authoritative=True" not in src and "and not tab_label" not in src:
            missing.append(app_id)
    assert missing == []


def test_run_compose_fresh_tab_ignores_global_ledger() -> None:
    """Behavioral pin for the manual-preamble path (#515)."""
    from apps.run_compose import handler as rc

    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            services, aid = make_services(Path(tmp))
            try:
                from core.app.app_manager import AppHandlerContext

                ctx = AppHandlerContext(
                    agent_app_mgr=services["agent_app_mgr"],
                    app_tab_mgr=services["app_tab_mgr"],
                )
                stub = type("H", (), {"ctx": ctx})()
                rc._STATE[aid] = {"loops": {"foreign-loop": {"done": True}}}
                out = rc.execute_run_compose(
                    {"agent_id": aid, "mode": "repeat", "op": "list",
                     "_tab_label": "fresh-tab"},
                    stub,
                )
                assert out["success"] is True
                assert out.get("rows") == []
                blob = str(out.get("state_json", "")) + str(out.get("rows", ""))
                assert "foreign" not in blob
            finally:
                rc._STATE.pop(aid, None)
                stop_services(services)
    finally:
        root.handlers = saved


def test_run_control_fresh_tab_ignores_global_ledger() -> None:
    """Behavioral pin for the fixed sibling preamble (#537)."""
    from apps.run_control import handler as rk

    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            services, aid = make_services(Path(tmp))
            try:
                from core.app.app_manager import AppHandlerContext

                services["alarm_scheduler"].stop()
                ctx = AppHandlerContext(
                    agent_app_mgr=services["agent_app_mgr"],
                    app_tab_mgr=services["app_tab_mgr"],
                )
                stub = type("H", (), {"ctx": ctx})()
                rk._STATE[aid] = {"traces": {"foreign-run": {"steps": [1, 2, 3]}}}
                out = rk.execute_run_control(
                    {"agent_id": aid, "mode": "trace", "op": "list",
                     "_tab_label": "fresh-tab"},
                    stub,
                )
                assert out["success"] is True
                assert out.get("rows") == []
                assert "foreign-run" not in str(out.get("state_json", ""))
            finally:
                rk._STATE.pop(aid, None)
                stop_services(services)
    finally:
        root.handlers = saved


def test_labeled_read_survives_many_tabs() -> None:
    """A labeled tab past the scan cap is still found precisely (#537).

    The capped prefix scan misses late tabs; the precise lookup must carry
    the ledger across calls even with 40+ filler tabs open.
    """
    from apps.run_control import handler as rk

    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            services, aid = make_services(Path(tmp))
            try:
                from core.app.app_manager import AppHandlerContext

                services["alarm_scheduler"].stop()
                install_app(services, aid, "run_control")
                install_app(services, aid, "list_directory")
                mgr = services["app_tab_mgr"]
                for i in range(45):
                    mgr.open_app(aid, "list_directory", tab_label=f"filler-{i}",
                                 params={"path": str(tmp)})
                mgr.open_app(aid, "run_control", tab_label="Control", params={})
                ctx = AppHandlerContext(
                    agent_app_mgr=services["agent_app_mgr"],
                    app_tab_mgr=services["app_tab_mgr"],
                )
                stub = type("H", (), {"ctx": ctx})()
                handler = rk.RunControlHandler(context=ctx)
                start = handler.execute(
                    {"agent_id": aid, "mode": "trace", "op": "start",
                     "run_id": "r1", "_tab_label": "Control"})
                assert start["success"] is True
                # The class wrapper echoes state into the tab via _update_tabs;
                # apply it the way the dispatch funnel does.
                mgr.process_tab_operations(start, aid)
                rec = handler.execute(
                    {"agent_id": aid, "mode": "trace", "op": "record",
                     "run_id": "r1",
                     "result_json": ('{"step": "1", "app_id": "fetch_url",'
                                     ' "status": "ok"}'),
                     "_tab_label": "Control"})
                assert rec["success"] is True, rec.get("error")
                assert rec.get("counts", {}).get("steps") == 1
            finally:
                stop_services(services)
    finally:
        root.handlers = saved
    """Behavioral pin for the fixed sibling preamble (#537)."""
    from apps.run_control import handler as rk

    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            services, aid = make_services(Path(tmp))
            try:
                from core.app.app_manager import AppHandlerContext

                ctx = AppHandlerContext(
                    agent_app_mgr=services["agent_app_mgr"],
                    app_tab_mgr=services["app_tab_mgr"],
                )
                stub = type("H", (), {"ctx": ctx})()
                rk._STATE[aid] = {"traces": {"foreign-run": {"steps": [1, 2, 3]}}}
                out = rk.execute_run_control(
                    {"agent_id": aid, "mode": "trace", "op": "list",
                     "_tab_label": "fresh-tab"},
                    stub,
                )
                assert out["success"] is True
                assert out.get("rows") == []
                assert "foreign-run" not in str(out.get("state_json", ""))
            finally:
                rk._STATE.pop(aid, None)
                stop_services(services)
    finally:
        root.handlers = saved
