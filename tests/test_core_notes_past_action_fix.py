"""Note commands leave a cause row in the agent's memory (#493).

Issue #493: the four agent-facing note commands mutated persistent memory and
the tab world on both dispatch paths without recording a past action — the
rebuilt ``__past_actions__`` showed the result but never the cause. Each
successful mutation now records one compact row (``note_result`` shape,
``app_id="__notes__"``, no title/body). Errors and owner-scoped no-ops stay
silent on both paths.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

from app_check import dispatch, make_services, result_of, stop_services
from log_service import DbLogHandler


def _note_rows(services, aid):
    return [
        json.loads(r.content) for r in
        services["past_actions_svc"].get_recent_actions(aid, 50)
        if getattr(r, "app_id", None) == "__notes__"
    ]


def _run_case(make_payload, action, note_id_key="note_id"):
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            services, aid = make_services(Path(tmp))
            try:
                services["alarm_scheduler"].stop()
                note_id = services["notes_manager"].create_note(
                    aid, "T", "body", 3)
                payload = make_payload(note_id)
                results = dispatch(services, aid, payload)
                data = result_of(results, payload["command"])
                assert data["success"] is True
                rows = _note_rows(services, aid)
                assert len(rows) == 1, rows
                assert rows[0]["action"] == action
                assert rows[0][note_id_key] == note_id
            finally:
                stop_services(services)
    finally:
        root.handlers = saved


def test_create_note_records_cause_row() -> None:
    """create_note persists one compact __notes__ past action."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            services, aid = make_services(Path(tmp))
            try:
                services["alarm_scheduler"].stop()
                results = dispatch(services, aid, {
                    "command": "create_note", "title": "T2", "content": "b"})
                data = result_of(results, "create_note")
                assert data["success"] is True
                rows = _note_rows(services, aid)
                assert len(rows) == 1, rows
                assert rows[0]["action"] == "created"
                assert rows[0]["note_id"] == data["note_id"]
            finally:
                stop_services(services)
    finally:
        root.handlers = saved


def test_edit_note_records_cause_row() -> None:
    """edit_note persists one compact __notes__ past action."""
    _run_case(lambda nid: {"command": "edit_note", "note_id": nid, "content": "b2"},
              "updated")


def test_reset_note_lifetime_records_cause_row() -> None:
    """reset_note_lifetime persists one compact __notes__ past action."""
    _run_case(
        lambda nid: {"command": "reset_note_lifetime", "note_id": nid,
                      "max_interactions": 9},
        "extended")


def test_delete_note_records_cause_row() -> None:
    """delete_note persists one compact __notes__ past action."""
    _run_case(lambda nid: {"command": "delete_note", "note_id": nid}, "deleted")
