"""Shared failure-result builder for app handlers."""
from __future__ import annotations

from typing import Any, Optional

from apps._lib.output import mark_truncated, truncate_text


def failure_result(app_id: str, error: Any, defaults: Optional[dict] = None, *,
                   max_chars: int = 1200, state: Optional[dict] = None,
                   summary: Optional[str] = None, omit_summary: bool = False) -> dict:
    """Build one canonical bounded ``success=False`` result dict.

    ``defaults`` preserves each app's field schema; the error is capped to
    ``max_chars`` with a ``truncated`` flag; an optional ``summary`` (or a
    ``"<app_id>: failed"`` fallback) is annotated via :func:`mark_truncated`.
    With ``omit_summary`` no ``past_action_summary`` key is set (for apps
    whose contract leaves the summary to the ``get_action_summary`` fallback).
    """
    err = "" if error is None else (error if isinstance(error, str) else str(error))
    err_capped, was_truncated, _ = truncate_text(err, max_chars=max_chars)
    res: dict[str, Any] = dict(defaults or {})
    res["success"] = False
    res["error"] = err_capped
    res["truncated"] = bool(res.get("truncated")) or was_truncated
    if not omit_summary:
        if summary is None:
            summary = f"{app_id}: failed"
        res["past_action_summary"] = mark_truncated(summary, res["truncated"])
    if state is not None:
        res["_state"] = state
    return res
