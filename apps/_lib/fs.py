from __future__ import annotations

import os
import re

from apps._lib.path_guard import get_allowed_roots, resolve_fs_path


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


def output_folder(params: dict, app_id: str) -> str:
    """Folder for files an app makes: the one asked for, else the agent's scratch folder."""
    config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
    config = {**config, "agent_id": re.sub(r"[^\w-]", "_", str(params.get("agent_id") or "agent"))}
    given = str(params.get("folder") or "").strip()[:1000]
    folder = resolve_fs_path(
        # Without a choice it is the last root: the agent's scratch folder.
        given or os.path.join(get_allowed_roots(config)[-1], app_id),
        app_config=config, allow_missing_leaf=True, expect="dir",
    )
    os.makedirs(folder, exist_ok=True)
    return folder


def save_new(folder: str, name: str, data: bytes) -> str:
    """Write a file under a free name, never over an existing one."""
    stem, ending = os.path.splitext(name)
    path, n = os.path.join(folder, name), 1
    while True:
        try:
            with open(path, "xb") as handle:
                handle.write(data)
            return path
        except FileExistsError:
            n += 1
            path = os.path.join(folder, f"{stem}-{n}{ending}")
