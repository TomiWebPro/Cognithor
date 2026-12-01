"""Shared helpers for rendering compact, consistent app tab interfaces.

These helpers format common header/section patterns used by app handlers.
Core appends the close tag for non-persistent tabs; do not include it here.
"""
from __future__ import annotations

from typing import Callable, Iterable, Optional

from apps._lib.output import truncate_text


def app_header(app_id: str, tab_label: Optional[str] = None) -> str:
    label = f" ({tab_label})" if tab_label else ""
    return f"[{app_id}]{label}"


def status_open() -> str:
    """Tautology removed (issue #331): a tab is rendered iff it is open.

    Kept as a no-op returning "" so existing handler call sites keep
    importing; build_interface() and the handlers below drop the entry.
    """
    return ""


def not_executed(hint: str) -> str:
    return f"  {hint}"


def error_line(result: Optional[dict], max_chars: int = 300) -> str:
    """Render the shared error line, bounding model-controlled text (issue #321).

    ``result["error"]`` echoes model-supplied values (paths, ids); without a
    bound one oversized value is re-rendered on every turn. The full error
    stays in tab params for ``execute`` — only the display is capped.
    """
    err = "Unknown error"
    if isinstance(result, dict):
        err = result.get("error", err)
    capped, _, _ = truncate_text(str(err), max_chars=max_chars,
                                 marker="... [truncated]")
    return f"  Error: {capped}"


def action_summary(result: dict, app_id: str, success) -> str:
    """Shared ``get_action_summary`` prologue (issue #279).

    Dozens of app handlers opened their override with the same two checks —
    honour an app-supplied ``past_action_summary``, then emit the standard
    ``<app> failed: ...`` line — differing only in the trailing success
    string. Factoring the prologue here keeps the human-visible
    ``__past_actions__`` wording consistent and makes the next app's
    override a one-liner. ``success`` is the app-specific success line;
    callers pass their exact string so rendered summaries are unchanged.
    """
    if result.get("past_action_summary"):
        return result["past_action_summary"]
    if not result.get("success"):
        return f"{app_id} failed: {result.get('error', 'unknown error')}"
    return success() if callable(success) else success


def join_lines(lines: Iterable[str]) -> str:
    return "\n".join(lines)


def tab_result(params: Optional[dict]) -> Optional[dict]:
    """Resolve the persisted result for interface rendering.

    Canonical ``result``/``last_result`` fallback shared by app handlers:
    returns ``params["result"]`` when present, else ``params["last_result"]``.
    """
    if not isinstance(params, dict):
        return None
    return params.get("result") or params.get("last_result")


def append_request_tail(lines: list, truncated: bool, *,
                        marker: str = "  ... (truncated)",
                        blank: bool = True) -> None:
    """Append the canonical request-tail truncation marker (idempotent)."""
    if not truncated:
        return
    if marker not in lines:
        lines.append(marker)
    if blank:
        lines.append("")


def build_interface(
    app_id: str,
    tab_label: Optional[str],
    request_lines: Iterable[str],
    result: Optional[dict],
    success_lines: Callable[[dict], Iterable[str]],
    empty_hint: str,
) -> str:
    """Build a standard app interface: header, open status, request, and state."""
    status = status_open()
    lines = [app_header(app_id, tab_label)] + ([status] if status else []) + [""]
    lines.extend(request_lines)

    if result and result.get("success"):
        lines.extend(success_lines(result))
    elif result:
        lines.append(error_line(result))
    else:
        lines.append(not_executed(empty_hint))
    return join_lines(lines)
