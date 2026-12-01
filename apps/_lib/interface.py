"""Shared helpers for rendering compact, consistent app tab interfaces.

These helpers format common header/section patterns used by app handlers.
Core appends the close tag for non-persistent tabs; do not include it here.
"""
from __future__ import annotations

from typing import Callable, Iterable, Optional


def app_header(app_id: str, tab_label: Optional[str] = None) -> str:
    label = f" ({tab_label})" if tab_label else ""
    return f"[{app_id}]{label}"


def status_open() -> str:
    return "  Status: Open"


def not_executed(hint: str) -> str:
    return f"  {hint}"


def error_line(result: Optional[dict]) -> str:
    err = "Unknown error"
    if isinstance(result, dict):
        err = result.get("error", err)
    return f"  Error: {err}"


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
    lines = [app_header(app_id, tab_label), status_open(), ""]
    lines.extend(request_lines)

    if result and result.get("success"):
        lines.extend(success_lines(result))
    elif result:
        lines.append(error_line(result))
    else:
        lines.append(not_executed(empty_hint))
    return join_lines(lines)
