"""Shared bounded context-window / snippet extractor for app handlers."""
from __future__ import annotations

from typing import Optional

from apps._lib.output import truncate_text


def context_window(text: Optional[str], center: int, *, before: int = 40,
                   after: int = 40, max_chars: int = 8000,
                   mode: str = "chars", marker: Optional[str] = None,
                   number_lines: bool = False,
                   focus_prefix: Optional[str] = None,
                   trunc_marker: Optional[str] = None) -> tuple[str, bool]:
    """Clamp a centered window around ``center`` and cap the rendered excerpt.

    ``mode="chars"`` windows on character offsets; ``mode="lines"`` windows on
    line offsets around the line containing ``center``. Always returns an
    explicit truncated flag and never exceeds ``max_chars``. ``trunc_marker``
    overrides the cap marker used by the internal truncation (default keeps
    the standard marker); ``marker`` is appended after capping when truncated.
    """
    if text is None:
        return "", False
    if not isinstance(text, str):
        text = str(text)
    truncated = False
    if mode == "lines":
        all_lines = text.splitlines()
        focus_idx = max(0, min(len(all_lines) - 1, center)) if all_lines else 0
        lo = max(0, focus_idx - before)
        hi = min(len(all_lines), focus_idx + after + 1)
        truncated = lo > 0 or hi < len(all_lines)
        window = all_lines[lo:hi]
        if number_lines:
            window = [f"{lo + i + 1}: {line}" for i, line in enumerate(window)]
        if focus_prefix is not None:
            marked = []
            for i, line in enumerate(window):
                marked.append(f"{focus_prefix}{line}" if lo + i == focus_idx else f" {line}")
            window = marked
        excerpt = "\n".join(window)
    else:
        # Clamp to the last valid index (mirrors slicing tolerance for
        # out-of-range foci); slicing caps the high end anyway.
        last = len(text) - 1 if text else 0
        center = max(0, min(last, center))
        lo = max(0, center - before)
        hi = min(len(text), center + after)
        truncated = lo > 0 or hi < len(text)
        excerpt = text[lo:hi]
    cap_kwargs: dict = {"max_chars": max_chars}
    if trunc_marker is not None:
        cap_kwargs["marker"] = trunc_marker
    excerpt, capped, _ = truncate_text(excerpt, **cap_kwargs)
    truncated = truncated or capped
    if truncated and marker:
        excerpt += marker
    return excerpt, truncated
