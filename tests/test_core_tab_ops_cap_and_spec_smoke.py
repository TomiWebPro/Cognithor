"""Smoke: AppTabManager read-cap boundaries + tab-spec edge handling.

Siblings pin the open->execute->close protocol, owner scoping and forged-key
stripping. This file fills two narrow gaps: the ``list_open_tabs`` cap
boundaries on the handler-context read path (``max_tabs=0`` / negative) and
the shape of a malformed ``_update_tabs`` spec, which both runner ``execute``
and simulator ``execute`` funnel through ``process_tab_operations``.

Observations are tab ids, stored params and exception types — never rendered
interface wording.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandlerContext

APP = "read_from_file"


def test_list_open_tabs_cap_boundaries() -> None:
    """Zero cap empties the view, negative slices from the end, 2 keeps the first two."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            opened = [mgr.open_app(aid, APP, tab_label=f"t{i}", params={"path": "/tmp"})[0]
                      for i in range(3)]
            ctx = AppHandlerContext(services["agent_app_mgr"], mgr)

            assert ctx.list_open_tabs(aid) and [r["id"] for r in ctx.list_open_tabs(aid)] == opened
            assert ctx.list_open_tabs(aid, max_tabs=0) == []
            assert [r["id"] for r in ctx.list_open_tabs(aid, max_tabs=-1)] == opened[:-1]
            assert [r["id"] for r in ctx.list_open_tabs(aid, max_tabs=2)] == opened[:2]
            assert ctx.list_open_tabs("unknown-agent", max_tabs=0) == []
        finally:
            stop_services(services)


def test_duplicate_label_tabs_close_scope() -> None:
    """Two tabs may share a label; closing one (or by app) leaves the owner's set coherent."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            other = services["agent_mgr"].create_agent(name="other").agent_id
            mgr = services["app_tab_mgr"]
            first, _ = mgr.open_app(aid, APP, tab_label="same", params={"path": "/tmp/one"})
            second, _ = mgr.open_app(aid, APP, tab_label="same", params={"path": "/tmp/two"})
            assert first != second

            mgr.update_tab_params(second, {"path": "/tmp/three"}, agent_id=aid)
            stored = {r.id: json.loads(r.params or "{}").get("path")
                      for r in mgr.list_open_apps(aid)}
            assert stored[first] == "/tmp/one"
            assert stored[second] == "/tmp/three"

            # A foreign agent cannot close the owner's tab; the owner can.
            assert mgr.close_tab(first, agent_id=other) is False
            assert mgr.get_open_app(first, agent_id=aid) is not None
            assert mgr.close_tab(first, agent_id=aid) is True
            assert [r.id for r in mgr.list_open_apps(aid)] == [second]

            # Bulk close by app removes the remaining ephemeral tab.
            mgr.close_tabs_by_app(aid, APP)
            assert mgr.list_open_apps(aid) == []
        finally:
            stop_services(services)


def test_nondict_update_tabs_spec_raises_without_mutating() -> None:
    """A non-dict ``_update_tabs`` entry aborts the funnel and changes no tab state.

    This is a reported product bug (core/app/app_manager.py:915-923 calls
    ``tab_spec.get(...)`` unguarded), not an endorsed contract: both execute
    paths share this funnel, so the same malformed handler result raises
    ``AttributeError`` in rehearsal and production alike. Pinned here so a
    future hardening fix flips this into a clean-error assertion.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(aid, APP, tab_label="keep", params={"path": "/tmp"})
            before = [(r.id, r.params) for r in mgr.list_open_apps(aid)]

            with pytest.raises(AttributeError):
                mgr.process_tab_operations({"_update_tabs": ["not-a-dict"]}, aid)

            assert [(r.id, r.params) for r in mgr.list_open_apps(aid)] == before
            assert mgr.get_open_app(tab_id, agent_id=aid) is not None
        finally:
            stop_services(services)
