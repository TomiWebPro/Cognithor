"""Filesystem path guard for Cognithor apps.

Default policy: paths must resolve under allowed roots (workspace-only by default).
Symlink escapes are rejected by resolving real paths.
"""
from __future__ import annotations

import os
from typing import Any, Iterable, Optional


class PathAccessError(ValueError):
    """Raised when a path is outside allowed filesystem roots."""


def _split_roots(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = [p.strip() for p in value.replace("\n", ",").split(",")]
        return [p for p in parts if p]
    if isinstance(value, Iterable):
        out: list[str] = []
        for item in value:
            if item is None:
                continue
            s = str(item).strip()
            if s:
                out.append(s)
        return out
    s = str(value).strip()
    return [s] if s else []


def get_allowed_roots(app_config: Optional[dict] = None, default_root: Optional[str] = None) -> list[str]:
    """Return resolved allowed root directories.

    Per-agent app config may provide `fs_allow_roots` or `allowed_roots` as a
    comma/newline-separated string or list. Defaults to workspace (cwd) plus
    the system temp directory so simulator/tests and scratch work function.
    """
    import tempfile

    cfg = app_config if isinstance(app_config, dict) else {}
    raw = cfg.get("fs_allow_roots", cfg.get("allowed_roots"))
    roots = _split_roots(raw)
    if not roots:
        roots = [default_root or os.getcwd(), tempfile.gettempdir()]
    resolved: list[str] = []
    for root in roots:
        try:
            resolved.append(os.path.realpath(os.path.abspath(os.path.expanduser(root))))
        except Exception:
            continue
    if not resolved:
        resolved = [os.path.realpath(os.path.abspath(default_root or os.getcwd()))]
    # de-duplicate preserving order
    seen = set()
    uniq = []
    for r in resolved:
        if r not in seen:
            seen.add(r)
            uniq.append(r)
    return uniq


def _is_within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except Exception:
        return False


def resolve_fs_path(
    raw_path: Any,
    *,
    app_config: Optional[dict] = None,
    default: str = ".",
    must_exist: Optional[bool] = None,
    expect: str = "any",  # any|file|dir
    allow_missing_leaf: bool = False,
) -> str:
    """Resolve and validate a filesystem path against allowed roots.

    - Expands ~ and makes absolute.
    - Uses realpath checks to reject symlink escapes.
    - `allow_missing_leaf`: for write targets, validates the nearest existing
      ancestor so new files/dirs can be created inside allowed roots.
    """
    if raw_path is None or str(raw_path).strip() == "":
        candidate = default
    else:
        candidate = str(raw_path)

    allowed_roots = get_allowed_roots(app_config)
    abs_path = os.path.abspath(os.path.expanduser(candidate))

    probe = abs_path
    if allow_missing_leaf and not os.path.exists(abs_path):
        # walk up to first existing ancestor
        probe = abs_path
        while True:
            parent = os.path.dirname(probe)
            if parent == probe or os.path.exists(probe):
                break
            probe = parent
        if not os.path.exists(probe):
            probe = os.path.dirname(abs_path) or abs_path

    try:
        real_probe = os.path.realpath(probe)
    except Exception:
        real_probe = probe

    if not any(_is_within(real_probe, root) for root in allowed_roots):
        roots_str = ", ".join(allowed_roots)
        raise PathAccessError(
            f"Path access denied: '{candidate}' resolves outside allowed roots [{roots_str}]"
        )

    # If target exists (or we are not allowing missing leaf), ensure target itself is inside.
    if os.path.exists(abs_path):
        real_target = os.path.realpath(abs_path)
        if not any(_is_within(real_target, root) for root in allowed_roots):
            roots_str = ", ".join(allowed_roots)
            raise PathAccessError(
                f"Path access denied: '{candidate}' resolves outside allowed roots [{roots_str}]"
            )
        resolved = real_target
    else:
        # keep intended absolute path for creation within allowed ancestor
        # but ensure its parent real path is inside (covered above)
        resolved = abs_path

    if must_exist is True and not os.path.exists(resolved):
        raise FileNotFoundError(resolved)
    if expect == "file" and os.path.exists(resolved) and not os.path.isfile(resolved):
        if os.path.isdir(resolved):
            raise IsADirectoryError(resolved)
    if expect == "dir" and os.path.exists(resolved) and not os.path.isdir(resolved):
        raise NotADirectoryError(resolved)

    return resolved


def path_error_result(err: Exception, raw_path: Any) -> dict:
    """Convert a path/IO exception into a standard app error result."""
    path_str = "" if raw_path is None else str(raw_path)
    if isinstance(err, PathAccessError):
        return {"success": False, "error": str(err), "path": path_str}
    if isinstance(err, FileNotFoundError):
        return {"success": False, "error": f"Path not found: {err}", "path": path_str}
    if isinstance(err, PermissionError):
        return {"success": False, "error": f"Permission denied: {err}", "path": path_str}
    if isinstance(err, IsADirectoryError):
        return {"success": False, "error": f"Is a directory: {err}", "path": path_str}
    if isinstance(err, NotADirectoryError):
        return {"success": False, "error": f"Not a directory: {err}", "path": path_str}
    return {"success": False, "error": str(err), "path": path_str}
