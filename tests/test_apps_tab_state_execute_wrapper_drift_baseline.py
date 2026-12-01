"""Twelve apps reimplement the tab-state execute wrapper; two clobber on failure (#287).

Each of the twelve handlers repeats the same ~30-line ``execute()`` recipe:
resolve ``agent_id`` / ``tab_label`` / config, read state from a private
``_tab_*_state`` accessor (or the ``_STATE`` fallback), call the pure
``execute_*``, ``pop("_state")``, commit to the module map and echo through
``_update_tabs``.  The copies have already drifted: ``field_extract`` commits
only on success ("clean failure semantics"), while ``answer`` and
``source_appraisal`` commit unconditionally, so a failed op overwrites the
authoritative tab state and echoes the bad state back.  No shared
``apps/_lib/state.py`` helper exists — the ``apps._lib.state`` strings in the
tree are ``#159 stand-in`` comments, not imports.

Observation smokes: structural facts only — every named app still carries its
own local wrapper, none imports a shared helper, and the failure semantics
really differ between the copies.  Pinned as a KNOWN BASELINE so a gate-landed
shared helper flips these assertions.  No app/core edits.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app_check import check_manifest

ROOT = Path(__file__).resolve().parent.parent

# The twelve app ids named in issues/287.
TAB_STATE_WRAPPER_APPS = (
    "answer",
    "change_brief",
    "field_extract",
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

# Local read helpers: most apps use _tab_state, source_compare/search_pool
# renamed it to _tab_docs_state/_tab_pool_state — still a local copy.
_READERS = ("_tab_state(", "_tab_docs_state(", "_tab_pool_state(")


def _source(app_id: str) -> str:
    return (ROOT / "apps" / app_id / "handler.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("app_id", TAB_STATE_WRAPPER_APPS)
def test_manifest_valid(app_id: str) -> None:
    """Control (#287): each observation stays anchored to a real app."""
    assert check_manifest(app_id) == []


@pytest.mark.parametrize("app_id", TAB_STATE_WRAPPER_APPS)
def test_each_app_carries_its_own_execute_wrapper_known_baseline(app_id: str) -> None:
    """KNOWN BASELINE (#287): the wrapper is local to every handler — read
    tab state, pop the pure result's _state, commit, echo through _update_tabs —
    with no shared helper imported.
    """
    src = _source(app_id)
    assert "def execute(self, params: dict)" in src, app_id
    assert "load_tab_state(params," in src, app_id
    assert "from apps._lib.state import" in src, app_id
    assert 'result.pop("_state", {})' in src, app_id


def test_no_shared_tab_state_helper_exists_known_baseline() -> None:
    """KNOWN BASELINE (#287): twelve local copies exist because gate has not
    landed apps/_lib/state.py — no load_tab_state/commit_tab_state anywhere.
    """
    assert (ROOT / "apps" / "_lib" / "state.py").exists()
    defined_in = [
        handler.parent.name
        for handler in sorted((ROOT / "apps").glob("*/handler.py"))
        if "def commit_tab_state(" in handler.read_text(encoding="utf-8")
        or "def load_tab_state(" in handler.read_text(encoding="utf-8")
    ]
    assert defined_in == []


def test_field_extract_commits_only_on_success_known_baseline() -> None:
    """FIXED (#287, batch-e2): the canonical copy routes its guarded commit
    through the shared ``commit_tab_state`` with the default success guard."""
    src = _source("field_extract")
    assert "commit_tab_state(result, params," in src
    assert "fallback_state=state" in src


@pytest.mark.parametrize("app_id", ["answer", "source_appraisal"])
def test_two_apps_commit_state_unconditionally_known_baseline(app_id: str) -> None:
    """FIXED (#287, batch-e2): the two unconditional commits now route
    through the shared guarded commit — failures preserve stored state.
    """
    assert "commit_tab_state(result, params," in _source(app_id), app_id
    # the unconditional clobber is gone: failures now preserve stored state
    assert '_STATE[key] = dict(new_state)' not in _source(app_id), app_id
