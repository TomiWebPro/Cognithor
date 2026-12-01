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
    # Split apps keep readers in modes_*/_shared; scan the dir.
    return "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted((ROOT / "apps" / app_id).glob("*.py"))
    )


@pytest.mark.parametrize("app_id", OWN_TAB_STATE_APPS)
def test_manifest_valid(app_id: str) -> None:
    """Control (#270): each observation stays anchored to a real app."""
    assert check_manifest(app_id) == []


@pytest.mark.parametrize("app_id", OWN_TAB_STATE_APPS)
def test_each_app_carries_its_own_tab_state_reader_known_baseline(app_id: str) -> None:
    """FIXED (#270, batch-e2): every handler delegates to the shared
    ``apps._lib.state.own_tab_state``; the local scan is gone.
    """
    src = _source(app_id)
    if app_id == "search_pool":
        # one legitimate cross-app read (web_search tabs) remains; the
        # own-tab reader itself delegates (see second assertion).
        assert src.count("ctx.list_open_tabs(agent_id") == 1, app_id
    else:
        assert "ctx.list_open_tabs(agent_id" not in src, app_id
    assert "own_tab_state(ctx, agent_id, _APP_ID, tab_label," in src, app_id


def test_no_shared_own_tab_state_helper_exists_known_baseline() -> None:
    """FIXED (#270, batch-e2): the shared helper landed once in
    ``apps/_lib/state.py`` — no handler defines its own copy.
    """
    assert (ROOT / "apps" / "_lib" / "state.py").exists()
    defined_in = [
        handler.parent.name
        for handler in sorted((ROOT / "apps").glob("*/handler.py"))
        if "def own_tab_state(" in handler.read_text(encoding="utf-8")
    ]
    assert defined_in == []


def test_local_readers_have_already_drifted_known_baseline() -> None:
    """FIXED (#270, batch-e2): the drifted variants are gone — one shared
    reader with ``json_string`` / ``skip_empty`` policies covers all three.
    """
    for app_id in ("answer", "diagnose", "change_brief", "research_loop"):
        handler_src = _source(app_id)
        assert "return own_tab_state(ctx, agent_id, _APP_ID, tab_label," in handler_src
        # no local max_tabs-bounded scan loop remains in the own-tab reader
        assert "rows = ctx.list_open_tabs(agent_id, max_tabs=40)" not in handler_src
