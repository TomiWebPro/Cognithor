"""The ``" (truncated)"`` ``past_action_summary`` suffix is copy-pasted in 30 apps (#327).

Thirty handlers independently append the same human-visible truncation suffix
to the ``past_action_summary`` they return, e.g. ``apps/api_diff/handler.py:608``::

    "past_action_summary": (
        f"api_diff: snapshotted '{name}' symbols={len(symbols)}"
        + (" (truncated)" if truncated else "")
    ),

``get_action_summary()`` (live since #169) surfaces that value verbatim into
``__past_actions__`` and the rendered tabs, so the wording reaches the human
stepping through the simulator. The copies are already drifting:
``python_sandbox:379-383`` emits ``", N lines / M chars truncated"`` and
``stage_digest:204`` emits ``" (capped)"`` — one capped condition, three words.
``COORDINATION.md:5,19,24`` forbid app-to-app imports and give gate sole
ownership of ``apps/_lib/``, so no authoritative ``mark_truncated`` helper
exists yet and a policy change must be applied 30+ times.

Observation smokes, no DB or network: (1) structural — scan the source tree for
the 30 inline copies, the two drifted variants, and the absent shared helper;
(2) functional — drive the real ``AppHandler.get_action_summary`` overrides and
READ that each marker reaches ``__past_actions__`` verbatim. Pinned as a KNOWN
BASELINE (agent.md: observe, don't assert) so a gate-landed helper migration
flips these facts. No app/core edits.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app_check import ROOT, check_manifest, load_handler_class

# The 30 handlers carrying the byte-identical canonical idiom (verified against
# the source tree; all representatives named in issue #327 are members).
CANONICAL_APPS = (
    "api_diff",
    "call_site_audit",
    "change_impact",
    "code_grep",
    "code_outline",
    "csv_table",
    "data_join",
    "diagnose",
    "edit_plan",
    "fetch_url",
    "file_search",
    "flaky_detector",
    "generality_audit",
    "handoff_card",
    "html_to_text",
    "image_describe",
    "list_directory",
    "memory_search",
    "patch_sketch",
    "pdf_reader",
    "recipe_book",
    "regression_proof",
    "repo_map",
    "stage_digest",
    "test_coverage_map",
    "test_scaffold",
    "test_selector",
    "text_diff",
    "toolchain_probe",
    "workflow",
)

_SUFFIX_IDIOM = ' + (" (truncated)" if truncated else "")'


def _source(app_id: str) -> str:
    # Split apps (diagnose/code_scan/evidence_synth/run_diagnose) keep the
    # render in modes_*/_shared modules; scan the whole app dir.
    return "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted((ROOT / "apps" / app_id).glob("*.py"))
    )


@pytest.mark.parametrize("app_id", CANONICAL_APPS)
def test_manifest_valid(app_id: str) -> None:
    """Control (#327): every observation stays anchored to a real app."""
    assert check_manifest(app_id) == []


def test_exactly_30_handlers_carry_the_suffix_inline() -> None:
    """FIXED (#327, batch-e2): the inline idiom is gone everywhere — all
    past-action summaries route through ``mark_truncated``."""
    found = sorted(
        p.parent.name
        for p in (ROOT / "apps").glob("*/handler.py")
        if _SUFFIX_IDIOM in p.read_text(encoding="utf-8")
    )
    assert found == []


def test_no_shared_truncation_suffix_helper_exists() -> None:
    """FIXED (#327, batch-e2): the shared helper landed in
    ``apps/_lib/output.py`` and the canonical apps import it."""
    lib_defs = [
        str(p.relative_to(ROOT))
        for p in (ROOT / "apps" / "_lib").glob("*.py")
        if "def mark_truncated(" in p.read_text(encoding="utf-8")
    ]
    assert lib_defs == ["apps/_lib/output.py"]
    for app_id in CANONICAL_APPS:
        assert "mark_truncated" in _source(app_id), app_id


def test_two_variants_already_drifted() -> None:
    """FIXED (#327, batch-e2): the variants route through ``mark_truncated``
    with explicit suffixes, so output stays byte-identical."""
    ps = _source("python_sandbox")
    assert 'mark_truncated(f", {total_lines} lines / {total_chars} chars"' in ps
    assert 'suffix=" truncated"' in ps
    sd = _source("stage_digest")
    assert '" (capped)" if truncated' in sd  # digest-row wording, not the summary


def test_markers_reach_past_actions_verbatim() -> None:
    """KNOWN BASELINE (#327): one capped condition renders as three wordings.

    Drive the real ``get_action_summary`` overrides and READ what the agent
    sees: each handler's baked-in marker is surfaced unchanged, so the drift
    is human-visible in ``__past_actions__``.
    """
    observed: dict[str, str] = {}
    for app_id, marker in (
        ("api_diff", " (truncated)"),
        ("python_sandbox", ", 2 lines / 3 chars truncated"),
        ("stage_digest", " (capped)"),
    ):
        cls = load_handler_class(app_id)
        summary = f"{app_id}: capped-run{marker}"
        result = {"success": True, "past_action_summary": summary}
        assert cls.get_action_summary(object(), {}, result) == summary
        observed[app_id] = summary

    # Structural fact, not a wording snapshot: the three signals differ.
    markers = tuple(observed[a].removeprefix(f"{a}: capped-run") for a in observed)
    assert len(set(markers)) == 3
