"""Tab-ops smoke: malformed specs and corrupt tab params at the turn boundary.

agent.md makes the simulator the contract — both paths rebuild the world from
``AppTabManager.get_agent_context()`` every turn, so anything that aborts a tab
operation or a tab sync breaks the human-simulation loop. Sibling files cover a
malformed *dict* ``_open_tabs`` entry and one generated-id collision; this file
probes the remaining shapes:

* a tab id that can never be generated uniquely (exhaustion guard),
* a non-dict ``_open_tabs`` entry (only ``ValueError`` is caught today),
* corrupt JSON in a ``__note__`` tab's params during the turn boundary.

Observations are tab rows and exceptions, never rendered interface wording.
The two divergences are recorded under ``xfail`` with the observed symptom and
reported to the gate; no product code is changed here.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

import core.app.app_manager as app_manager
from app_check import install_app, make_services, stop_services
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


def test_tab_id_exhaustion_fails_loudly(monkeypatch) -> None:
    """After 100 collisions, open_app gives up rather than reusing a tab id."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            services["svc"].execute(
                "INSERT INTO agent_open_apps (id, agent_id, app_id, params) VALUES (?,?,?,?)",
                ("taken", aid, APP, "{}"),
            )
            monkeypatch.setattr(app_manager, "generate_tab_id", lambda: "taken")
            with pytest.raises(RuntimeError):
                services["app_tab_mgr"].open_app(aid, APP, tab_label="x", params={})
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="product bug: process_tab_operations catches only ValueError, so a non-dict _open_tabs entry raises AttributeError and aborts the batch", strict=False)
@pytest.mark.parametrize("bad_spec", ["bad", None, 42, ["x"]])
def test_nondict_open_tab_spec_does_not_abort_batch(bad_spec) -> None:
    """A non-dict entry should be skipped like a malformed dict, not crash."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            before = len(mgr.list_open_apps(aid))
            mgr.process_tab_operations({"_open_tabs": [
                bad_spec,
                {"app_id": APP, "tab_label": "valid", "params": {}},
            ]}, aid)
            after = mgr.list_open_apps(aid)
            assert len(after) == before + 1
            assert [t.tab_label for t in after] == ["valid"]
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="product bug: sync_notes_tabs / _increment_note_counts call json.loads on __note__ params unguarded, so corrupt params crash get_agent_context on every turn", strict=False)
def test_corrupt_note_tab_params_survive_turn_boundary() -> None:
    """A corrupt __note__ params blob must not break context rebuild."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            note_id = services["notes_manager"].create_note(aid, "T", "body", 3)
            tab_id, _ = mgr.open_app(
                aid, "__note__", params={"note_id": note_id}, is_persistent=False)
            mgr._svc.execute(
                "UPDATE agent_open_apps SET params = ? WHERE id = ?", ("{not-json", tab_id))

            # These three run on every production / simulator turn.
            mgr.sync_notes_tabs(aid, services["notes_manager"])
            mgr._increment_note_counts(aid, services["notes_manager"])
            ctx = mgr.get_agent_context(aid, notes_manager=services["notes_manager"])
            assert isinstance(ctx, str)
        finally:
            stop_services(services)
