"""``context_audit`` scans the whole live-tab store twice per execute (#293).

With no caller-supplied ``audit_state``, ``ContextAuditHandler.execute`` calls
``_live_records`` twice: once at the configured ``max_tabs`` (60 by default) to
build the capped descriptor set, and a second time at ``_HARD_MAX_TABS`` (100)
only to recover its own tab's stored ``audit_state``. Both calls go through
``ctx.list_open_tabs`` -> ``SELECT *`` plus a JSON parse of every tab's params.
The descriptor builder also materializes each tab's full ``interface_text``
merely to compute ``chars = len(itext)``. The first scan's rows already contain
everything the second one looks for, so the work is pure per-turn waste.

Observation smokes: structural facts only (the number and width of the accessor
calls, and that the full stored render is loaded just to count its length),
never descriptor wording, ids or timestamps. The double scan and full-body read were pinned as KNOWN BASELINEs; the
fix computes one scan and consumes the cheap ``interface_chars`` length.
These tests pin the FIXED contract.
"""

from __future__ import annotations

import json
import logging

import pytest

import apps.context_audit.handler as ca
from log_service import DbLogHandler

BIG_INTERFACE = "IFACE-SENTINEL-293-" + ("X" * 40000)
SMALL_INTERFACE = "small"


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


class _SpyCtx:
    """Minimal injected context: records every live-tab accessor call."""

    def __init__(self, rows: list[dict]):
        self.rows = rows
        self.calls: list[int] = []

    def get_app_config(self, agent_id: str, app_id: str) -> dict:
        return {}

    def list_open_tabs(self, agent_id: str, max_tabs: int | None = None) -> list[dict]:
        self.calls.append(max_tabs)
        return list(self.rows)


def _row(app_id: str, label: str, interface_text: str, params: dict) -> dict:
    return {
        "id": f"tab-{app_id}-{label}",
        "app_id": app_id,
        "tab_label": label,
        "interface_text": interface_text,
        "interface_chars": len(interface_text),
        "params": json.dumps(params),
    }


def _rows() -> list[dict]:
    return [
        _row("read_from_file", "big", BIG_INTERFACE, {"updated_turn": 1}),
        _row("context_audit", "audit", SMALL_INTERFACE,
             {"audit_state": {"rows": []}, "updated_turn": 2}),
    ]


def _capture_live_records(monkeypatch) -> dict:
    """Stub the pure reducer so the handler's read shape is directly observable."""
    captured: dict = {}

    def fake_reduce(**kwargs):
        captured.update(kwargs)
        return {"success": True, "rows": [], "close_list": []}

    monkeypatch.setattr(ca, "execute_context_audit", fake_reduce)
    return captured


def test_no_audit_state_scans_the_live_tab_store_twice(monkeypatch) -> None:
    """FIXED (#293): one full-width scan; descriptors and own-tab lookup share it."""
    captured = _capture_live_records(monkeypatch)
    ctx = _SpyCtx(_rows())
    handler = ca.ContextAuditHandler(context=ctx)

    handler.execute({"agent_id": "agent-1", "_tab_label": "audit"})

    # One read at the hard cap (100); the capped descriptor set and the
    # own-tab lookup both derive from it.
    assert ctx.calls == [100]
    assert len(captured["live_records"]) == 2
    assert captured["live_own_state"] == {"rows": []}


def test_full_interface_text_is_loaded_only_to_count_its_chars(monkeypatch) -> None:
    """FIXED (#293): the cheap ``interface_chars`` field feeds the count."""
    captured = _capture_live_records(monkeypatch)
    ctx = _SpyCtx(_rows())
    handler = ca.ContextAuditHandler(context=ctx)

    handler.execute({"agent_id": "agent-1"})

    descriptor = next(
        r for r in captured["live_records"] if r["app_id"] == "read_from_file"
    )
    # The descriptor keeps only the length — the body itself never reaches
    # the context — and the length comes from the cheap bounded field.
    assert descriptor["chars"] == len(BIG_INTERFACE)
    assert descriptor["chars"] > 40000
    assert "interface_text" not in descriptor


def test_explicit_audit_state_skips_both_live_scans(monkeypatch) -> None:
    """Control: the offline ``audit_state`` path does no live-tab read at all."""
    _capture_live_records(monkeypatch)
    ctx = _SpyCtx(_rows())
    handler = ca.ContextAuditHandler(context=ctx)

    handler.execute({"agent_id": "agent-1", "audit_state": {"rows": []}})

    assert ctx.calls == []
