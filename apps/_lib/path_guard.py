"""Filesystem path guard for Cognithor apps.

Default policy: paths must resolve under allowed roots (workspace-only by default).
The shared system temp directory is never an implicit root (issue #449).
Symlink escapes are rejected by resolving real paths.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterable, Optional


class PathAccessError(ValueError):
    """Raised when a path is outside allowed filesystem roots."""


# Issue #288: the extension directory the harness imports/executes lives under
# the same default jail root (the process CWD).  A model with an ordinary file
# app could therefore plant `apps/<id>/handler.py` and have it exec_module'd
# in-process on the next scan.  This deny-list is checked by every writing app
# on the fully resolved path and is independent of `app_config`, so no
# `fs_allow_roots` / `allowed_roots` value can override it.
_PROJECT_ROOT = Path(__file__).resolve().parents[2]

_SERVICE_SOURCE_DIRS = (
    "apps",
    "core",
    "endpoint",
    "api_service",
    "apps_service",
    "cli_service",
    "sim_agent_service",
    "secure_db_service",
    "log_service",
    "agents_service",
)
_SERVICE_CONFIG_DIRS = ("data", ".git")
_SERVICE_DENIED_FILE_NAMES = frozenset({
    "endpoint_config.json", "cognithor.db", "cognithor_logs.db",
    ".env", ".git-credentials", ".netrc", "id_rsa", "id_ed25519",
})
_SERVICE_DENIED_SUFFIXES = (".pem", ".key", ".p12", ".pfx")
SERVICE_WRITE_DENIED = (
    "Service source and configuration paths are not writable by apps "
    "(issues #231/#288)"
)


def service_path_error(resolved: str) -> Optional[str]:
    """Return an observable policy error for a service-owned path.

    Denies the imported source tree (`apps/`, `core/`, services), root-level
    ``.py`` files, the service DB directory, ``.git/`` and credential/key-style
    file names.  Callers must pass the realpath returned by
    :func:`resolve_fs_path`; evaluating this before the containment check would
    let a symlinked alias hide the real target.
    """
    try:
        path = Path(os.path.realpath(resolved))
    except Exception:
        return None
    if path.parent == _PROJECT_ROOT and path.suffix == ".py":
        return SERVICE_WRITE_DENIED
    for name in _SERVICE_SOURCE_DIRS + _SERVICE_CONFIG_DIRS:
        denied_dir = (_PROJECT_ROOT / name).resolve()
        if path == denied_dir or denied_dir in path.parents:
            return SERVICE_WRITE_DENIED
    lc_name = path.name.lower()
    if lc_name in _SERVICE_DENIED_FILE_NAMES or lc_name.endswith(_SERVICE_DENIED_SUFFIXES):
        return SERVICE_WRITE_DENIED
    return None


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

    Default is workspace-only: the process working directory (or
    `default_root`). The system temp directory is NEVER an implicit root —
    it is world-writable and shared across users/sessions (issue #449), so
    granting it by default voided the jail. Widen explicitly with
    `fs_allow_roots` / `allowed_roots`.

    When the per-agent config carries an `agent_id`, a private scratch
    directory `<workspace>/.cognithor-scratch/<agent_id>` (created 0700) is
    added so agents keep a writable scratch area without the shared /tmp.
    """
    cfg = app_config if isinstance(app_config, dict) else {}
    raw = cfg.get("fs_allow_roots", cfg.get("allowed_roots"))
    roots = _split_roots(raw)
    if not roots:
        roots = [default_root or os.getcwd()]
        agent_id = str(cfg.get("agent_id") or "").strip().replace("/", "_")
        if agent_id:
            scratch = os.path.join(
                roots[0], ".cognithor-scratch", agent_id,
            )
            try:
                os.makedirs(scratch, mode=0o700, exist_ok=True)
                try:
                    os.chmod(scratch, 0o700)
                except OSError:
                    pass
                roots.append(scratch)
            except OSError:
                pass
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
