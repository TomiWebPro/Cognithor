"""plan_rehearsal/plan_validate multiply max_chars into unrendered blobs (#451).

Both planners clamp ``max_chars`` to 20,000 but then multiply it before capping
a field they never draw in the tab interface: ``plan_rehearsal`` builds
``resolved_params_json`` with ``max(max_chars * len(steps), 600)`` (up to
800,000 chars at 40 steps), and ``plan_validate`` builds ``ordered_steps`` /
``next_hint`` with ``max_chars * 12`` (up to 240,000 chars). The oversized
string is echoed in the execute result, copied wholesale into ``_update_tabs``
params, then re-serialized and hashed by ``_interface_render_key`` on every
context rebuild — paid every turn while never rendered by ``success_lines()``.

Observation smokes, no wording snapshots: structural facts (the multipliers,
the advertised hard caps, and the absent render reference) plus real executes
showing the echoed/persisted blob exceeds the declared ``max_chars`` and is
absent from the rebuilt interface. Pinned as a KNOWN BASELINE so the app-local
fixed-bound fix flips these. No app/core/issue edits.
"""

from __future__ import annotations

import inspect

from app_check import ROOT

from apps.plan_rehearsal.handler import (
    PlanRehearsalHandler,
    generate_plan_rehearsal_interface,
)
from apps.plan_validate.handler import execute_plan_validate

SENTINEL = "SENTINEL451"


def _steps(n: int, marker: str) -> list:
    return [
        {
            "app_id": "read_from_file",
            "tab_label": f"s{i}",
            "params": {"payload": marker + "Z" * 600},
        }
        for i in range(n)
    ]


def test_cap_multipliers_and_absent_render_reference_known_baseline() -> None:
    """KNOWN BASELINE (#451): advertised cap is multiplied; blob unrendered."""
    rh = (ROOT / "apps" / "plan_rehearsal" / "handler.py").read_text(encoding="utf-8")
    va = (ROOT / "apps" / "plan_validate" / "handler.py").read_text(encoding="utf-8")

    assert "_HARD_MAX_STEPS = 40" in rh and "_HARD_MAX_CHARS = 20000" in rh
    assert "_HARD_MAX_CHARS = 20000" in va
    assert "resolved_params_json" in rh
    assert "max(max_chars * len(steps), 600)" in rh
    assert "full = _json_line(ordered_list, max_chars * 12)" in va

    # 20000 * 40 = 800,000 (rehearsal) and 20000 * 12 = 240,000 (validate).
    assert 20000 * 40 == 800_000 and 20000 * 12 == 240_000

    # The rehearsal interface renders report/rows/refs/workflow_params only.
    iface = inspect.getsource(generate_plan_rehearsal_interface)
    assert "resolved_params_json" not in iface


def test_rehearsal_echoes_and_persists_oversized_blob_known_baseline() -> None:
    """KNOWN BASELINE (#451): a 26 KB field beats the 20 KB cap and is stored."""
    result = PlanRehearsalHandler().execute({
        "mode": "readiness",
        "steps": _steps(40, SENTINEL),
        "max_steps": 40,
        "max_rows": 60,
        "max_chars": 20000,
        "tab_label": "plan",
    })
    assert result["success"] is True

    blob = result["resolved_params_json"]
    assert len(blob) > 20000  # advertised cap broken by the step-count multiplier
    assert len(blob) <= 20000 * 40
    assert SENTINEL in blob

    # Copied wholesale into the tab params, not a rendered projection.
    tabs = result["_update_tabs"]
    assert tabs[0]["params"]["result"]["resolved_params_json"] == blob

    # The rebuilt tab stays compact: the giant field is paid via params/rehash,
    # not shown to the human (success_lines never references it).
    rendered = generate_plan_rehearsal_interface({"result": result}, tab_label="plan")
    assert len(rendered) < 2000


def test_validate_echoes_oversized_order_blobs_known_baseline() -> None:
    """KNOWN BASELINE (#451): ordered_steps/next_hint beat the 20 KB cap."""
    marker = SENTINEL + "V"
    result = execute_plan_validate(
        mode="order",
        steps=_steps(40, marker),
        max_steps=40,
        max_rows=60,
        max_chars=20000,
    )
    assert result["success"] is True
    assert result["step_count"] == 40

    full = result["ordered_steps"]
    assert len(full) > 20000  # capped at 20000*12, not 20000
    assert len(full) <= 20000 * 12
    assert marker in full
    assert len(result["next_hint"]) > 20000
