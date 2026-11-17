from __future__ import annotations

import os


def format_size(size: int) -> str:
    """Format a byte size into a short human-readable string."""
    try:
        size = int(size)
    except (TypeError, ValueError):
        return "?"
    if size < 0:
        size = 0
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    if size < 1024 * 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    return f"{size / (1024 * 1024 * 1024):.1f} GB"


def normalize_path(path: str | None, default: str = ".") -> str:
    """Expand ~ and return an absolute path (no existence check)."""
    raw = default if path is None else path
    raw = str(raw)
    if raw.strip() == "":
        raw = default
    return os.path.abspath(os.path.expanduser(raw))
