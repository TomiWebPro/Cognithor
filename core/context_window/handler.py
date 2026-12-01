from __future__ import annotations

import math
from typing import Optional

from core.app.app_manager import AppHandler


def _coerce_number(value, default: float) -> float:
    """Coerce a stored param to a finite float, falling back to ``default``.

    Issue #257: a model can open ``__context_window__`` with arbitrary params
    (e.g. ``{"used_tokens": "abc"}``); without coercion the next context
    rebuild crashes with ``TypeError`` on both dispatch paths.
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return number


class ContextWindowHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        used_tokens = _coerce_number(params.get("used_tokens", 0), 0)
        max_tokens = _coerce_number(params.get("max_tokens", 4096), 4096)
        if max_tokens < 0:
            max_tokens = 0
        label = f" ({tab_label})" if tab_label else ""

        if max_tokens > 0:
            pct = (used_tokens / max_tokens) * 100
        else:
            pct = 0

        lines = [
            f"[Context Window]{label}",
            "  Status: Open",
            "",
            f"  Tokens: {used_tokens:,.0f} / {max_tokens:,.0f}",
            f"  Usage: {pct:.1f}% full",
        ]
        return "\n".join(lines)

    def execute(self, params: dict) -> dict:
        return {"success": True, "type": "system_context_window"}
