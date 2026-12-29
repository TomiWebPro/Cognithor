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
            "",
            f"  Tokens: {used_tokens:,.0f} / {max_tokens:,.0f}",
            f"  Usage: {pct:.1f}% full",
        ]
        # Itemised screen usage: the operator owns cleanup decisions, so
        # the meter names the visible tabs consuming the screen (largest
        # first, bounded) with the ids hide_tab/close take. Params may be
        # model-forged (#257), so every field is coerced defensively.
        breakdown = params.get("tab_breakdown")
        entries = []
        if isinstance(breakdown, list):
            for entry in breakdown:
                if not isinstance(entry, dict):
                    continue
                entries.append({
                    "tab_id": str(entry.get("tab_id") or ""),
                    "app_id": str(entry.get("app_id") or "?")[:60],
                    "tab_label": str(entry.get("tab_label") or "")[:60],
                    "tokens": _coerce_number(entry.get("tokens"), 0),
                })
        if entries:
            entries.sort(key=lambda e: -e["tokens"])
            lines.append("")
            lines.append("  Tab usage (largest first; hide_tab/close by id):")
            for entry in entries[:8]:
                share = (entry["tokens"] / used_tokens * 100) if used_tokens > 0 else 0
                label_suffix = f" ({entry['tab_label']})" if entry["tab_label"] else ""
                lines.append(
                    f"    {entry['app_id']}{label_suffix} id={entry['tab_id']}: "
                    f"~{entry['tokens']:,.0f} tok ({share:.0f}%)"
                )
            overflow = len(entries) - 8
            if overflow > 0:
                lines.append(f"    +{overflow} more tabs")
        hidden_count = _coerce_number(params.get("hidden_tab_count"), 0)
        if hidden_count > 0:
            lines.append(f"  Hidden by you: {hidden_count:,.0f} tabs (unhide_tab to restore)")
        return "\n".join(lines)

    def execute(self, params: dict) -> dict:
        return {"success": True, "type": "system_context_window"}
