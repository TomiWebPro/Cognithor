"""Tab ops: duplicate labels, first-match updates and ownership scopes.

Sibling smokes pin a single open/close, the open→close→reopen cycle and a
labeled ``_update_tabs`` against one tab. This one covers the case a human can
create by accident: two live tabs for the same app carrying the *same* label.
The manager must keep them as distinct records, target at most one of them
when an app-emitted ``_update_tabs`` names that label, and let ownership checks
close only the caller's own tab.

Observations are tab ids and the params we wrote — never rendered wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, install_app, make_services, stop_services
from log_service import DbLogHandler

APP = "list_directory"
LABEL = "Duplicate"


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


def _params(mgr, tab_id: str, aid: str) -> dict:
    rec = mgr.get_open_app(tab_id, agent_id=aid)
    params = json.loads(rec.params) if rec and rec.params else {}
    params.pop("agent_id", None)
    return params


def _ephemeral(mgr, aid: str) -> list:
    return [t for t in mgr.list_open_apps(aid) if not t.is_persistent]


def test_legacy_duplicate_labels_update_only_the_first_tab() -> None:
    assert check_manifest(APP) == []
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        first_dir, second_dir = tmp / "one", tmp / "two"
        first_dir.mkdir()
        second_dir.mkdir()
        (first_dir / "a.txt").write_text("a")
        (second_dir / "b.txt").write_text("b")

        services, aid = make_services(tmp)
        try:
            mgr = services["app_tab_mgr"]
            install_app(services, aid, APP)

            first, _ = mgr.open_app(aid, APP, tab_label=LABEL,
                                    params={"path": str(first_dir)})
            second, _ = mgr.open_app(aid, APP, tab_label="Legacy",
                                     params={"path": str(second_dir)})
            services["svc"].execute("UPDATE agent_open_apps SET tab_label = ? WHERE id = ?",
                                    (LABEL, second))
            assert first != second
            assert len(_ephemeral(mgr, aid)) == 2

            # An app-emitted update naming the shared label may touch one of
            # them; the other must keep the params it was opened with.
            mgr.process_tab_operations({"_update_tabs": [{
                "app_id": APP, "tab_label": LABEL, "params": {"marker": "set"},
            }]}, aid)
            written = [_params(mgr, first, aid), _params(mgr, second, aid)]
            assert written[0]["marker"] == "set"
            assert "marker" not in written[1]
            assert [p["path"] for p in written] == [str(first_dir), str(second_dir)]

            # Ownership: a foreign agent cannot read or close either tab.
            foreign = services["agent_mgr"].create_agent(name="foreign").agent_id
            assert mgr.get_open_app(first, agent_id=foreign) is None
            assert mgr.close_tab(first, agent_id=foreign) is False
            assert len(_ephemeral(mgr, aid)) == 2

            # The real owner closes exactly one tab per successful call; a
            # repeated close is a clean no-op on both the owned and legacy paths.
            assert mgr.close_tab(first, agent_id=aid) is True
            assert mgr.close_tab(first, agent_id=aid) is False
            assert mgr.close_tab(first) is False
            assert [t.id for t in _ephemeral(mgr, aid)] == [second]
            assert mgr.get_open_app(first) is None  # no legacy ghost record
            assert mgr.close_tab(second, agent_id=aid) is True
            assert _ephemeral(mgr, aid) == []
        finally:
            stop_services(services)


def test_unlabeled_update_is_a_noop_when_only_duplicate_labels_exist() -> None:
    """With no unlabeled tab, an _update_tabs lacking tab_label changes nothing."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        services, aid = make_services(tmp)
        try:
            mgr = services["app_tab_mgr"]
            install_app(services, aid, APP)
            one, _ = mgr.open_app(aid, APP, tab_label=LABEL,
                                  params={"path": str(work)})

            mgr.process_tab_operations({"_update_tabs": [{
                "app_id": APP, "params": {"marker": "must-not-land"},
            }]}, aid)

            assert "marker" not in _params(mgr, one, aid)
            assert _params(mgr, one, aid)["path"] == str(work)
            assert [t.id for t in _ephemeral(mgr, aid)] == [one]
        finally:
            stop_services(services)
