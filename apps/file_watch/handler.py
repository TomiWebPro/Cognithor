from __future__ import annotations

import os
from typing import Optional

from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler


def _entry_info(full_path: str, is_dir: bool) -> dict:
    try:
        st = os.stat(full_path)
        size = 0 if is_dir else st.st_size
        mtime = st.st_mtime_ns
    except OSError:
        size = 0
        mtime = 0
    return {
        "type": "dir" if is_dir else "file",
        "size": size,
        "mtime": mtime,
    }


def _build_snapshot(
    path: str,
    recursive: bool = False,
    include_hidden: bool = False,
    app_config: Optional[dict] = None,
) -> tuple[dict | None, str | None, str]:
    if not path:
        return None, "path is required", ""

    try:
        abs_path = resolve_fs_path(
            path,
            app_config=app_config,
            default=".",
            must_exist=True,
        )
    except Exception as e:
        err = path_error_result(e, path)
        return None, err.get("error", str(e)), err.get("path", "")

    snapshot: dict[str, dict] = {}

    if os.path.isfile(abs_path):
        snapshot["."] = _entry_info(abs_path, is_dir=False)
        return snapshot, None, abs_path

    if not os.path.isdir(abs_path):
        return None, f"Not a file or directory: {abs_path}", abs_path

    if recursive:
        for dirpath, dirnames, filenames in os.walk(abs_path, followlinks=False):
            if not include_hidden:
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                filenames = [f for f in filenames if not f.startswith(".")]
            rel_dir = os.path.relpath(dirpath, abs_path)
            if rel_dir != ".":
                snapshot[rel_dir] = _entry_info(dirpath, is_dir=True)
            for name in sorted(filenames):
                fp = os.path.join(dirpath, name)
                rel = os.path.relpath(fp, abs_path)
                snapshot[rel] = _entry_info(fp, is_dir=False)
            for name in sorted(dirnames):
                dp = os.path.join(dirpath, name)
                rel = os.path.relpath(dp, abs_path)
                snapshot[rel] = _entry_info(dp, is_dir=True)
    else:
        try:
            with os.scandir(abs_path) as it:
                for entry in it:
                    if not include_hidden and entry.name.startswith("."):
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        is_dir = False
                    snapshot[entry.name] = _entry_info(entry.path, is_dir=is_dir)
        except OSError as e:
            return None, str(e), abs_path

    return snapshot, None, abs_path


def _diff_snapshots(previous: dict, current: dict) -> dict:
    prev_keys = set(previous.keys())
    curr_keys = set(current.keys())
    added = sorted(curr_keys - prev_keys)
    removed = sorted(prev_keys - curr_keys)
    modified = []
    for key in sorted(prev_keys & curr_keys):
        p = previous.get(key) or {}
        c = current.get(key) or {}
        if p.get("mtime") != c.get("mtime") or p.get("size") != c.get("size") or p.get("type") != c.get("type"):
            modified.append(key)
    return {"added": added, "removed": removed, "modified": modified}


def execute_file_watch(
    path: str,
    recursive: bool = False,
    include_hidden: bool = False,
    previous_snapshot: Optional[dict] = None,
    app_config: Optional[dict] = None,
) -> dict:
    snapshot, error, abs_path = _build_snapshot(
        path,
        recursive=recursive,
        include_hidden=include_hidden,
        app_config=app_config,
    )
    if error:
        return {"success": False, "error": error, "path": abs_path}

    if isinstance(previous_snapshot, dict):
        changes = _diff_snapshots(previous_snapshot, snapshot)
        has_changes = bool(changes["added"] or changes["removed"] or changes["modified"])
        compared = True
    else:
        changes = {"added": [], "removed": [], "modified": []}
        has_changes = False
        compared = False

    return {
        "success": True,
        "path": abs_path,
        "recursive": bool(recursive),
        "include_hidden": bool(include_hidden),
        "snapshot": snapshot,
        "entry_count": len(snapshot),
        "changes": changes,
        "has_changes": has_changes,
        "compared": compared,
    }


def generate_file_watch_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    label = f" ({tab_label})" if tab_label else ""
    lines = [
        f"[file_watch]{label}",
        "  Status: Open",
        "",
    ]

    if result is None:
        result = params.get("result") or params.get("last_result")

    path = params.get("path", "")
    if path:
        lines.append(f"  Requested path: {path}")

    if result and result.get("success"):
        lines.append(f"  Path: {result.get('path', path)}")
        lines.append(f"  Recursive: {result.get('recursive', False)}  Hidden: {result.get('include_hidden', False)}")
        lines.append(f"  Entries: {result.get('entry_count', 0)}")
        if result.get("compared"):
            changes = result.get("changes", {})
            added = changes.get("added", [])
            removed = changes.get("removed", [])
            modified = changes.get("modified", [])
            if result.get("has_changes"):
                lines.append("  Changes: detected")
                if added:
                    lines.append(f"    + added ({len(added)}): {', '.join(added[:10])}" + (" ..." if len(added) > 10 else ""))
                if removed:
                    lines.append(f"    - removed ({len(removed)}): {', '.join(removed[:10])}" + (" ..." if len(removed) > 10 else ""))
                if modified:
                    lines.append(f"    * modified ({len(modified)}): {', '.join(modified[:10])}" + (" ..." if len(modified) > 10 else ""))
            else:
                lines.append("  Changes: none")
        else:
            lines.append("  Changes: baseline snapshot taken (pass previous_snapshot to compare)")
        lines.append("")
        lines.append("  Snapshot (first 20):")
        snap = result.get("snapshot", {})
        for i, (name, info) in enumerate(sorted(snap.items())):
            if i >= 20:
                lines.append(f"    ... and {len(snap) - 20} more")
                break
            t = "d" if info.get("type") == "dir" else "f"
            lines.append(f"    [{t}] {name}  size={info.get('size', 0)} mtime={info.get('mtime', 0)}")
    elif result:
        lines.append(f"  Error: {result.get('error', 'Unknown error')}")
        if result.get("path"):
            lines.append(f"  Path: {result['path']}")
    else:
        lines.append("  Not executed yet. Run execute with {\"path\": \"...\"} to snapshot.")

    return "\n".join(lines)


class FileWatchHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        return generate_file_watch_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        result = execute_file_watch(
            params.get("path", ""),
            recursive=bool(params.get("recursive", False)),
            include_hidden=bool(params.get("include_hidden", False)),
            previous_snapshot=params.get("previous_snapshot"),
            app_config=params.get("_app_config"),
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            result["_update_tabs"] = [
                {
                    "app_id": "file_watch",
                    "tab_label": tab_label,
                    "params": {"result": result},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            if result.get("compared"):
                c = result.get("changes", {})
                total = len(c.get("added", [])) + len(c.get("removed", [])) + len(c.get("modified", []))
                state = f"{total} change(s)" if result.get("has_changes") else "no changes"
                return f"Watched {result.get('path')} -> {state}"
            return f"Snapshot {result.get('path')} ({result.get('entry_count', 0)} entries)"
        return f"File watch failed: {result.get('error', 'unknown error')}"
