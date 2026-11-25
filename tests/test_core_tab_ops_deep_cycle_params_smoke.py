"""Tab ops: ``_json_persist_safe`` breaks cycles through *ancestors*.

Sibling smokes pin the direct self-reference (``l.append(l)`` / ``d["self"]=d``)
of ``_json_persist_safe`` (core/app/app_manager.py:94-126). A handler can also
emit a two-level back-reference — a list holding a container that points back
to that list — and the recursion must still terminate on the ``open_app`` and
``update_tab_params`` writes. A human must get readable tab JSON, not a
``ValueError: Circular reference detected`` that aborts the turn.

Observations are the parsed stored params and the fact that a context build
still succeeds — never rendered wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import _CIRCULAR_REF_MARKER
from log_service import DbLogHandler

APP = "list_directory"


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


def _stored(services: dict, aid: str, tab_id: str) -> dict:
    rec = services["app_tab_mgr"].get_open_app(tab_id, agent_id=aid)
    assert rec is not None
    return json.loads(rec.params)


def _list_through_dict() -> tuple[list, dict]:
    """A list containing a dict that points back to the list."""
    loop: list = []
    holder = {"back": loop}
    loop.append(holder)
    return loop, holder


def test_open_app_breaks_a_list_dict_list_cycle() -> None:
    """A grandparent back-reference is marked, not fatal, on open."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            outer, _holder = _list_through_dict()
            inner: list = []
            ring = [inner]
            inner.append(ring)  # list -> list -> list (grandparent edge)
            tab_id, _ = services["app_tab_mgr"].open_app(
                aid, APP, params={"via_dict": outer, "via_list": inner})
            stored = _stored(services, aid, tab_id)
            assert stored["via_dict"] == [{"back": _CIRCULAR_REF_MARKER}]
            assert stored["via_list"] == [[_CIRCULAR_REF_MARKER]]
            assert services["app_tab_mgr"].get_agent_context(
                aid, notes_manager=services["notes_manager"])
        finally:
            stop_services(services)


def test_update_tab_params_breaks_a_grandparent_cycle() -> None:
    """The merge path applies the same ancestor guard without dropping keys."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            tab_id, _ = services["app_tab_mgr"].open_app(
                aid, APP, params={"keep": "yes"})
            loop, _holder = _list_through_dict()
            services["app_tab_mgr"].update_tab_params(
                tab_id, {"deep": loop}, agent_id=aid)
            stored = _stored(services, aid, tab_id)
            assert stored["keep"] == "yes"
            assert stored["deep"] == [{"back": _CIRCULAR_REF_MARKER}]
        finally:
            stop_services(services)
