"""14 apps reimplement "read my own tab state" instead of a shared helper (#270).

The fixes for #143/#163/#196 taught 14 apps to read their own persisted tab
state back through ``AppHandlerContext.list_open_tabs``. Each grew its own
private copy of the same algorithm: filter rows by ``app_id``/``tab_label``,
``json.loads`` the ``params``, guard the state key. Only the app id and key
differ, and the copies have already drifted (``answer`` wraps row access in
``_row_get``, ``diagnose`` tuple-unpacks, ``change_brief`` uses a different
key guard). Builders may not add the shared helper (gate owns
``apps/_lib/``), so no ``own_tab_state`` exists in the tree yet.

Observation smokes: structural facts only — every app still carries its own
local reader, none imports a shared one, and the variants really differ.
Pinned as a KNOWN BASELINE so the gate-landed helper migration flips them.
No app/core edits.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app_check import check_manifest

ROOT = Path(__file__).resolve().parent.parent

# The 14 app ids named in issues/270.
OWN_TAB_STATE_APPS = (
    "answer",
    "change_brief",
    "diagnose",
    "field_extract",
    "generality_audit",
    "provenance_check",
    "query_reformer",
    "relevance_score",
    "search_pool",
    "source_appraisal",
    "source_compare",
    "source_dedup",
    "source_diversity",
    "temporal_audit",
)


def _source(app_id: str) -> str:
    return (ROOT / "apps" / app_id / "handler.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("app_id", OWN_TAB_STATE_APPS)
def test_manifest_valid(app_id: str) -> None:
    """Control (#270): each observation stays anchored to a real app."""
    assert check_manifest(app_id) == []


@pytest.mark.parametrize("app_id", OWN_TAB_STATE_APPS)
def test_each_app_carries_its_own_tab_state_reader_known_baseline(app_id: str) -> None:
    """KNOWN BASELINE (#270): the sanctioned accessor is reimplemented in
    every handler — list_open_tabs, filter by app/label, json.loads params,
    guard the state key — with no shared helper imported.
    """
    src = _source(app_id)
    assert "ctx.list_open_tabs(agent_id" in src, app_id
    assert "json.loads(" in src, app_id
    assert "own_tab_state" not in src, app_id
    assert "from apps._lib.state import" not in src, app_id


def test_no_shared_own_tab_state_helper_exists_known_baseline() -> None:
    """KNOWN BASELINE (#270): 14 local copies exist because the shared helper
    gate owns has not landed — no apps/_lib/state.py and no own_tab_state
    definition anywhere in the app tree.
    """
    assert not (ROOT / "apps" / "_lib" / "state.py").exists()
    defined_in = [
        handler.parent.name
        for handler in sorted((ROOT / "apps").glob("*/handler.py"))
        if "def own_tab_state(" in handler.read_text(encoding="utf-8")
    ]
    assert defined_in == []


def test_local_readers_have_already_drifted_known_baseline() -> None:
    """KNOWN BASELINE (#270): three of the copies already took different
    shapes — a defensive row getter, a tuple-unpack predicate and a distinct
    state-key guard — which is the duplication drift the issue names.
    """
    assert "def _row_get(" in _source("answer")
    assert 'app_id, label, raw = str(row.get("app_id")' in _source("diagnose")
    assert 'params.get("state_json")' in _source("change_brief")
