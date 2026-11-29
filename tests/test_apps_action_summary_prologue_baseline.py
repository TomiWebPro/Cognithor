"""``get_action_summary()`` passthrough + failure prologue copy-pasted (#279).

Issue #279: 24 handlers carry the same three-line prologue in their
``get_action_summary`` override — honour an app-supplied
``past_action_summary``, then emit the standard ``<app> failed: ...`` line —
with only the trailing success line app-specific. A source scan of the current
tree finds 23 byte-identical copies (the representatives the issue names are
all in that set); the wider family of ~49 handlers carrying the failure string
has already drifted: many use ``result.get(...) or ...`` for the passthrough
and check success first, so the human-visible ``__past_actions__`` wording is
inconsistent. Gate owns ``apps/_lib/``, so no shared ``action_summary`` helper
exists yet.

Observation smokes: structural facts plus real ``get_action_summary`` calls
through the handler classes. Pinned as a KNOWN BASELINE so a gate-landed
helper migration flips these assertions. No app/core edits.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app_check import check_manifest, load_handler_class

ROOT = Path(__file__).resolve().parent.parent

# The 23 handlers whose get_action_summary opens with the exact three-line
# prologue (verified against the source tree; all representatives named in
# issues/279 are members).
PROLOGUE_APPS = (
    "api_diff",
    "call_site_audit",
    "change_impact",
    "code_gate",
    "code_grep",
    "code_outline",
    "code_scan",
    "commit_message",
    "edit_plan",
    "flaky_detector",
    "git",
    "html_to_text",
    "launch_decision",
    "patch_sketch",
    "plan_rehearsal",
    "python_sandbox",
    "regression_proof",
    "repo_map",
    "test_coverage_map",
    "test_scaffold",
    "test_selector",
    "text_diff",
    "toolchain_probe",
)

# Members of the wider failure-string family that took a different shape —
# ``past_action_summary or ...`` and success checked first — the drift #279
# names. They must NOT be mistaken for the canonical prologue copies.
DRIFTED_FAMILY_APPS = (
    "agent_chat",
    "agent_mail",
    "context_audit",
    "cron_job",
    "notify",
    "web_search",
)


def _source(app_id: str) -> str:
    return (ROOT / "apps" / app_id / "handler.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("app_id", PROLOGUE_APPS)
def test_manifest_valid(app_id: str) -> None:
    """Control (#279): every observation stays anchored to a real app."""
    assert check_manifest(app_id) == []


@pytest.mark.parametrize("app_id", PROLOGUE_APPS)
def test_each_app_carries_its_own_prologue_known_baseline(app_id: str) -> None:
    """KNOWN BASELINE (#279): the passthrough + failure prologue is local to
    every handler; no shared ``action_summary`` helper is imported.
    """
    src = _source(app_id)
    assert 'if result.get("past_action_summary"):' in src, app_id
    assert 'return result["past_action_summary"]' in src, app_id
    assert 'if not result.get("success"):' in src, app_id
    assert "failed: {result.get('error', 'unknown error')}" in src, app_id
    assert "def action_summary(" not in src, app_id
    assert "import action_summary" not in src, app_id


def test_no_shared_action_summary_helper_exists_known_baseline() -> None:
    """KNOWN BASELINE (#279): gate has not landed a shared helper — no
    ``action_summary`` is defined anywhere in the app tree, and
    ``apps/_lib/interface.py`` does not offer one.
    """
    defined_in = [
        handler.parent.name
        for handler in sorted((ROOT / "apps").glob("*/handler.py"))
        if "def action_summary(" in handler.read_text(encoding="utf-8")
    ]
    assert defined_in == []
    interface = (ROOT / "apps" / "_lib" / "interface.py").read_text(encoding="utf-8")
    assert "def action_summary(" not in interface


@pytest.mark.parametrize("app_id", PROLOGUE_APPS)
def test_passthrough_and_failure_line_are_identical_known_baseline(app_id: str) -> None:
    """KNOWN BASELINE (#279): a supplied ``past_action_summary`` is returned
    verbatim and every failure renders the same ``<app> failed: <error>`` line.
    """
    cls = load_handler_class(app_id)
    sentinel = cls.get_action_summary(object(), {}, {"past_action_summary": "SENTINEL"})
    assert sentinel == "SENTINEL"

    failed = cls.get_action_summary(object(), {}, {"success": False, "error": "boom"})
    assert failed == f"{app_id} failed: boom"


def test_wider_family_has_already_drifted_known_baseline() -> None:
    """KNOWN BASELINE (#279): the broader failure-string family uses ``or``
    for the passthrough and reorders the success check — the inconsistency
    the shared helper is meant to reconcile.
    """
    for app_id in DRIFTED_FAMILY_APPS:
        src = _source(app_id)
        assert 'result.get("past_action_summary") or' in src, app_id
        assert 'if result.get("success"):' in src, app_id
        assert "failed: {result.get('error', 'unknown error')}" in src, app_id
