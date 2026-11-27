"""Consolidated apps emit ready-to-paste handoffs to deleted app ids (#261).

``agent.md:14`` records the 129 -> 74 app consolidation, but several handlers
still render ``Next:`` / ``Blocking:`` hints naming app ids that no longer
exist as ``apps/<id>/manifest.py``. ``code_gate`` ingest mode emits a JSON
handoff to ``claim_extract``, which every ``open`` path funnels through
``AppTabManager.open_app`` — the single choke point that rejects unknown ids.
A human rehearsing in the simulator therefore cannot follow the hint, and the
dead text is re-rendered in the tab every turn (open issue #261).

These are observation smokes: structural facts only (hint parseability, live
manifest presence, and whether the choke point accepts the id), never rendered
wording. The failure is pinned as a KNOWN BASELINE so reconciling the handoffs
against the live registry can flip the baseline assertions.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, result_of, stop_services
from log_service import DbLogHandler

ROOT = Path(__file__).resolve().parent.parent
SAFE_TEXT = "plain benign text line"
LIVE_APP = "claim_audit"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def test_handoff_to_a_live_app_id_opens_a_tab() -> None:
    """Control: the open->execute loop works when the handoff id is live."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            install_app(services, aid, "code_gate")
            install_app(services, aid, LIVE_APP)

            hint = {"app_id": LIVE_APP, "action": {"text": "x"}}
            opened = result_of(dispatch(services, aid, {
                "command": "open", "app_id": hint["app_id"], "params": {},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == LIVE_APP
        finally:
            stop_services(services)


def test_code_gate_handoff_names_a_dead_app_id() -> None:
    """KNOWN BASELINE (#261): safe ingest emits a Next hint to a deleted app.

    The hint is a ready-to-paste ``open_app`` payload, but its target has no
    live manifest and the shared choke point raises ``ValueError`` for it.
    Reconciling the handoff against the live registry must flip both asserts.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            install_app(services, aid, "code_gate")

            data = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "code_gate",
                "action": {"mode": "ingest", "text": SAFE_TEXT},
            }), "execute")
            assert data["safe"] is True

            hint = json.loads(data["next_hint"])
            dead_id = hint["app_id"]
            assert dead_id != LIVE_APP

            # Structural fact: no live app directory backs the handoff id ...
            assert not (ROOT / "apps" / dead_id / "manifest.py").exists()
            # ... so the human cannot paste it into an open command: every
            # path funnels through open_app, which rejects unknown ids.
            with pytest.raises(ValueError):
                services["app_tab_mgr"].open_app(
                    aid, dead_id, tab_label="dead-handoff", params={},
                )
        finally:
            stop_services(services)
