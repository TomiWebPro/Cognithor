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
    - Resolves the FULL path with realpath (including the final component) and
      rejects anything that resolves outside an allowed root. realpath follows
      symlinks even when the leaf is broken, closing the write-through-symlink
      jail escape.
    - `allow_missing_leaf`: for write targets, new files/dirs inside allowed
      roots are permitted; full realpath resolution makes the containment
      check cover missing leaves without an ancestor-only shortcut.
    """
    if raw_path is None or str(raw_path).strip() == "":
        candidate = default
    else:
        candidate = str(raw_path)

    allowed_roots = get_allowed_roots(app_config)
    abs_path = os.path.abspath(os.path.expanduser(candidate))

    # Resolve the FULL path, including the final component, with realpath.
    # Unlike os.path.exists()/lexists(), realpath() follows a symlink at the
    # leaf even when its target does not exist yet (a "broken" symlink). That
    # was the jail escape: an in-root symlink pointing at an out-of-root target
    # used to pass the nearest-existing-ancestor check, then the caller's
    # open(path, "w") followed it and wrote outside the allowed roots. Resolving
    # the whole path here closes the gap for every caller of this shared guard
    # (write_to_file, patch_apply, ...) at a single point.
    try:
        real_path = os.path.realpath(abs_path)
    except Exception:
        real_path = abs_path

    if not any(_is_within(real_path, root) for root in allowed_roots):
        roots_str = ", ".join(allowed_roots)
        raise PathAccessError(
            f"Path access denied: '{candidate}' resolves outside allowed roots [{roots_str}]"
        )

    # `allow_missing_leaf` is kept for API compatibility: the full realpath
    # containment check above already covers in-root creation targets, missing
    # leaves and missing intermediate directories, so no ancestor walk-up or
    # existence-based special case is needed.

    if must_exist is True and not os.path.exists(real_path):
        raise FileNotFoundError(real_path)
    if expect == "file" and os.path.exists(real_path) and not os.path.isfile(real_path):
        if os.path.isdir(real_path):
            raise IsADirectoryError(real_path)
    if expect == "dir" and os.path.exists(real_path) and not os.path.isdir(real_path):
        raise NotADirectoryError(real_path)

    # Return the fully resolved path so callers never re-follow a symlink at
    # the final component (e.g. open(path, "w")) and escape the jail.
    return real_path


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
