"""Tab ops smoke: non-JSON-native params are coerced before persistence.

``_json_persist_safe`` (core/app/app_manager.py:94-126) is reached from both
``open_app`` and ``update_tab_params``. The suite asserts its cycle guard
(dict/list back-references) but never its other coercion branches: ``set`` /
``tuple`` become lists and an otherwise unserializable object becomes its
string form. A handler that passes those values must not abort the turn or
leave an unreadable tab row.

Observations are the stored ``params`` JSON and its types — never wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from log_service import DbLogHandler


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


def _stored_params(services: dict, aid: str, tab_id: str) -> dict:
    rec = services["app_tab_mgr"].get_open_app(tab_id, agent_id=aid)
    assert rec is not None
    return json.loads(rec.params)


def test_open_app_coerces_set_tuple_and_object_params() -> None:
    """set -> sorted list, tuple -> list, unknown object -> string on open."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, "list_directory")
            tid, _ = services["app_tab_mgr"].open_app(
                aid, "list_directory", params={
                    "tags": {"b", "a"},
                    "pair": (1, 2),
                    "odd": object(),
                },
            )
            params = _stored_params(services, aid, tid)
            assert isinstance(params["tags"], list)
            assert sorted(params["tags"]) == ["a", "b"]
            assert params["pair"] == [1, 2]
            assert isinstance(params["odd"], str)
            # The trusted acting-agent key survives the coercion unchanged.
            assert params["agent_id"] == aid
        finally:
            stop_services(services)


def test_update_tab_params_coerces_frozenset_and_nested_tuple() -> None:
    """A later update applies the same coercion without dropping stored params."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, "list_directory")
            tid, _ = services["app_tab_mgr"].open_app(
                aid, "list_directory", params={"keep": "yes"})
            services["app_tab_mgr"].update_tab_params(
                tid, {"frozen": frozenset([3]), "nested": (("x",),)},
                agent_id=aid,
            )
            params = _stored_params(services, aid, tid)
            assert params["keep"] == "yes"
            assert isinstance(params["frozen"], str)
            assert params["nested"] == [["x"]]
        finally:
            stop_services(services)
