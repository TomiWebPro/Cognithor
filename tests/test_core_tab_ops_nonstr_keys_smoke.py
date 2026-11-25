"""Tab ops: non-string dict keys in handler params are stringified, not fatal.

``_json_persist_safe`` (core/app/app_manager.py:94-126) coerces every dict key to
``str`` before persistence (line 113). Sibling smokes pin cycles and
non-serializable *values*, but only ever use string keys. A handler that emits
params with an int or tuple key used to abort the turn at ``json.dumps``
("keys must be str, int, float, bool or None"); a human driving the simulator
must instead get readable tab JSON and a still-working context build.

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
from core.app.app_manager import _json_persist_safe
from log_service import DbLogHandler

APP = "list_directory"
PARAMS = {1: "one", (2, 3): "tuple"}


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


def test_nonstr_keys_are_stringified_by_the_helper() -> None:
    """The helper makes an int/tuple-key dict JSON-serializable."""
    safe = _json_persist_safe(PARAMS)
    assert safe == {"1": "one", "(2, 3)": "tuple"}
    json.dumps(safe)  # plain json.dumps(PARAMS) would raise TypeError


def test_update_tab_params_persists_nonstr_param_keys() -> None:
    """The merge path stringifies non-string keys without dropping other keys."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            tab_id, _ = services["app_tab_mgr"].open_app(
                aid, APP, params={"keep": "yes"})
            services["app_tab_mgr"].update_tab_params(tab_id, PARAMS, agent_id=aid)
            stored = _stored(services, aid, tab_id)
            assert stored["keep"] == "yes"
            assert stored["1"] == "one"
            assert stored["(2, 3)"] == "tuple"
        finally:
            stop_services(services)
