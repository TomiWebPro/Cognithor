"""plan_rehearsal/plan_validate bound their unrendered JSON blobs (#451).

Both planners used to multiply ``max_chars`` before capping a field they never
draw in the tab interface (``resolved_params_json``; ``ordered_steps`` /
``next_hint``). That string is echoed in the execute result, copied into
``_update_tabs`` params and re-hashed on every context rebuild. The fields now
have a fixed 3,000-char bound. The file keeps its original name.

Observation smokes, no wording snapshots: structural facts plus real executes.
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


FIXED_CAP = 3000


def test_cap_is_fixed_and_blob_is_still_unrendered() -> None:
    """#451: no step-count or x12 multiplier on the unrendered fields."""
    rh = (ROOT / "apps" / "plan_rehearsal" / "handler.py").read_text(encoding="utf-8")
    va = (ROOT / "apps" / "plan_validate" / "handler.py").read_text(encoding="utf-8")

    assert "_HARD_MAX_STEPS = 40" in rh and "_HARD_MAX_CHARS = 20000" in rh
    assert "_HARD_MAX_CHARS = 20000" in va
    assert "max_chars * len(steps)" not in rh
    assert "max_chars * 12" not in va

    # The rehearsal interface renders report/rows/refs/workflow_params only.
    iface = inspect.getsource(generate_plan_rehearsal_interface)
    assert "resolved_params_json" not in iface


def test_rehearsal_echoes_and_persists_a_bounded_blob() -> None:
    """#451: 40 oversized steps still store at most 3,000 chars."""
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
    assert SENTINEL in blob
    assert len(blob) <= FIXED_CAP

    tabs = result["_update_tabs"]
    assert tabs[0]["params"]["result"]["resolved_params_json"] == blob

    rendered = generate_plan_rehearsal_interface({"result": result}, tab_label="plan")
    assert len(rendered) < 2000


def test_validate_echoes_bounded_order_blobs() -> None:
    """#451: ordered_steps/next_hint stay within the fixed bound."""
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
    assert marker in full
    assert len(full) <= FIXED_CAP
    assert len(result["next_hint"]) <= FIXED_CAP
