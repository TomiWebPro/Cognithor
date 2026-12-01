from __future__ import annotations

import json
import os
from typing import Optional

from apps._lib.path_guard import (PathAccessError, path_error_result, resolve_fs_path,
                                  service_path_error)
from apps._lib.output import truncate_text
from core.app.app_manager import AppHandler
from apps._lib.interface import tab_result

# The execute result is (a) persisted into tab params via _update_tabs and
# (b) serialized wholesale into past actions by the runner/simulator. Since the
# context is rebuilt every turn, keep the payload that leaves the app bounded:
# a deterministic sample plus the real totals/truncation flags. Diffing uses
# the same bounded view on both sides so repeated watches stay stable.
_MAX_RESULT_ENTRIES = 200
_MAX_RESULT_CHANGES = 50

# Collection itself must be bounded too: scanning a huge recursive tree before
# diffing can stall a simulator turn. Per-agent config may only tighten this
# hard cap, never raise it, and traversal stops at the budget with a flag.
_MAX_SCAN_ENTRIES = 2000


def _scan_limit(app_config: Optional[dict]) -> int:
    try:
        configured = int((app_config or {}).get("max_scan_entries", _MAX_SCAN_ENTRIES))
    except (TypeError, ValueError):
        configured = _MAX_SCAN_ENTRIES
    return min(max(configured, 1), _MAX_SCAN_ENTRIES)


def _bounded_snapshot(snapshot: dict) -> tuple[dict, int, bool]:
    """Return (sorted bounded sample, real entry count, truncated flag)."""
    keys = sorted(snapshot)
    total = len(keys)
    if total > _MAX_RESULT_ENTRIES:
        return {k: snapshot[k] for k in keys[:_MAX_RESULT_ENTRIES]}, total, True
    return {k: snapshot[k] for k in keys}, total, False


def _bounded_changes(changes: dict) -> tuple[dict, dict, bool]:
    """Return (bounded name lists, real per-kind counts, truncated flag)."""
    bounded: dict[str, list[str]] = {}
    counts: dict[str, int] = {}
    truncated = False
    for kind in ("added", "removed", "modified"):
        items = list(changes.get(kind, []))
        counts[kind] = len(items)
        if len(items) > _MAX_RESULT_CHANGES:
            bounded[kind] = items[:_MAX_RESULT_CHANGES]
            truncated = True
        else:
            bounded[kind] = items
    return bounded, counts, truncated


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
) -> tuple[dict | None, str | None, str, bool]:
    if not path:
        return None, "path is required", "", False

    try:
        abs_path = resolve_fs_path(
            path,
            app_config=app_config,
            default=".",
            must_exist=True,
        )
        # Issues #182/#483: deny service-owned paths before snapshotting.
        _denied = service_path_error(abs_path)
        if _denied:
            return None, _denied, path, False
    except Exception as e:
        err = path_error_result(e, path)
        return None, err.get("error", str(e)), err.get("path", ""), False

    limit = _scan_limit(app_config)
    snapshot: dict[str, dict] = {}
    truncated = False

    if os.path.isfile(abs_path):
        snapshot["."] = _entry_info(abs_path, is_dir=False)
        return snapshot, None, abs_path, False

    if not os.path.isdir(abs_path):
        return None, f"Not a file or directory: {abs_path}", abs_path, False

    if recursive:
        for dirpath, dirnames, filenames in os.walk(abs_path, followlinks=False):
            # Issues #182/#483: never descend into service-owned paths.
            dirnames[:] = [d for d in dirnames
                           if not service_path_error(os.path.join(dirpath, d))]
            filenames = [f for f in filenames
                         if not service_path_error(os.path.join(dirpath, f))]
            if len(snapshot) >= limit:
                truncated = True
                dirnames[:] = []
                break
            if not include_hidden:
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                filenames = [f for f in filenames if not f.startswith(".")]
            # Stable iteration order makes repeated bounded watches comparable.
            dirnames.sort()
            rel_dir = os.path.relpath(dirpath, abs_path)
            if rel_dir != ".":
                snapshot[rel_dir] = _entry_info(dirpath, is_dir=True)
            for name in sorted(filenames):
                if len(snapshot) >= limit:
                    truncated = True
                    dirnames[:] = []
                    break
                fp = os.path.join(dirpath, name)
                rel = os.path.relpath(fp, abs_path)
                snapshot[rel] = _entry_info(fp, is_dir=False)
            if truncated:
                break
            for name in dirnames:
                if len(snapshot) >= limit:
                    truncated = True
                    dirnames[:] = []
                    break
                dp = os.path.join(dirpath, name)
                rel = os.path.relpath(dp, abs_path)
                snapshot[rel] = _entry_info(dp, is_dir=True)
    else:
        try:
            with os.scandir(abs_path) as it:
                for entry in it:
                    if service_path_error(os.path.join(abs_path, entry.name)):
                        continue
                    if len(snapshot) >= limit:
                        truncated = True
                        break
                    if not include_hidden and entry.name.startswith("."):
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        is_dir = False
                    snapshot[entry.name] = _entry_info(entry.path, is_dir=is_dir)
        except OSError as e:
            return None, str(e), abs_path, False

    # Traversal stops at the budget, so no stats are spent on entries past it.
    return snapshot, None, abs_path, truncated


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
    snapshot, error, abs_path, scan_truncated = _build_snapshot(
        path,
        recursive=recursive,
        include_hidden=include_hidden,
        app_config=app_config,
    )
    if error:
        return {"success": False, "error": error, "path": abs_path}

    # Bound what is returned/persisted: cap the snapshot sample and the change
    # lists, keeping real totals and explicit truncation flags for observability.
    stored_snapshot, entry_count, snapshot_truncated = _bounded_snapshot(snapshot)

    if isinstance(previous_snapshot, dict):
        previous_sample = _bounded_snapshot(previous_snapshot)[0]
        # Issue #415: diff two bounded views. Diffing a bounded previous
        # sample against the FULL current snapshot reported every entry
        # beyond the stored sample as phantom "added" on repeat watches.
        changes = _diff_snapshots(previous_sample, stored_snapshot)
        has_changes = bool(changes["added"] or changes["removed"] or changes["modified"])
        compared = True
    else:
        changes = {"added": [], "removed": [], "modified": []}
        has_changes = False
        compared = False

    bounded_changes, change_counts, changes_truncated = _bounded_changes(changes)

    return {
        "success": True,
        "path": abs_path,
        "recursive": bool(recursive),
        "include_hidden": bool(include_hidden),
        "snapshot": stored_snapshot,
        "entry_count": entry_count,
        "stored_entry_count": len(stored_snapshot),
        "snapshot_truncated": snapshot_truncated or scan_truncated,
        "scan_truncated": scan_truncated,
        "scan_limit": _scan_limit(app_config),
        "changes": bounded_changes,
        "change_counts": change_counts,
        "changes_truncated": changes_truncated,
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
        "",
    ]

    if result is None:
        result = tab_result(params)

    path = params.get("path", "")
    if path:
        # Issue #473: cap the display; execute keeps the full value.
        lines.append(f"  Requested path: {truncate_text(str(path), max_chars=200, marker='...')[0]}")

    if result and result.get("success"):
        # Issue #473: drop the duplicate when it merely repeats the request.
        result_path = str(result.get("path", path) or "")
        if result_path and result_path != str(path or ""):
            lines.append(f"  Path: {truncate_text(result_path, max_chars=200, marker='...')[0]}")
        lines.append(f"  Recursive: {result.get('recursive', False)}  Hidden: {result.get('include_hidden', False)}")
        entries_line = f"  Entries: {result.get('entry_count', 0)}"
        if result.get("snapshot_truncated"):
            entries_line += f" (showing {result.get('stored_entry_count', 0)}, truncated)"
        lines.append(entries_line)
        if result.get("scan_truncated"):
            lines.append(f"  Scan: truncated at {result.get('scan_limit', _MAX_SCAN_ENTRIES)} entries — narrow path or recursive scope")
        if result.get("compared"):
            changes = result.get("changes", {})
            counts = result.get("change_counts", {})
            added = changes.get("added", [])
            removed = changes.get("removed", [])
            modified = changes.get("modified", [])
            if result.get("has_changes"):
                lines.append("  Changes: detected")
                for mark, kind, items in (("+ added", "added", added), ("- removed", "removed", removed), ("* modified", "modified", modified)):
                    if not items:
                        continue
                    total = counts.get(kind, len(items))
                    suffix = " ..." if len(items) > 10 or total > len(items) else ""
                    lines.append(f"    {mark} ({len(items)} of {total}): {', '.join(items[:10])}{suffix}")
                if result.get("changes_truncated"):
                    lines.append(f"    (change lists capped at {_MAX_RESULT_CHANGES} each)")
            else:
                lines.append("  Changes: none")
        else:
            lines.append("  Changes: baseline snapshot taken (pass previous_snapshot to compare)")
        lines.append("")
        lines.append("  Snapshot (first 20):")
        snap = result.get("snapshot", {})
        for i, (name, info) in enumerate(sorted(snap.items())):
            if i >= 20:
                lines.append(f"    ... and {len(snap) - 20} more shown")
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
        tab_label = params.get("_tab_label") or params.get("tab_label")
        agent_id = params.get("agent_id", "")
        previous_snapshot = params.get("previous_snapshot")
        used_stored_baseline = False
        # Issue #570: the tab already stores the baseline — reuse it instead
        # of forcing the agent to repaste the whole snapshot every turn. An
        # explicitly supplied previous_snapshot still wins as an override.
        if not isinstance(previous_snapshot, dict) and tab_label and self.ctx is not None:
            try:
                for row in self.ctx.list_open_tabs(agent_id) or []:
                    if not isinstance(row, dict):
                        continue
                    if row.get("app_id") != "file_watch":
                        continue
                    if tab_label and row.get("tab_label") != tab_label:
                        continue
                    raw_params = row.get("params") or "{}"
                    try:
                        tab_params = json.loads(raw_params) if isinstance(raw_params, str) else raw_params
                    except (ValueError, TypeError):
                        continue
                    stored_snap = (tab_params.get("result") or {}).get("snapshot")
                    if isinstance(stored_snap, dict):
                        previous_snapshot = stored_snap
                        used_stored_baseline = True
                        break
            except Exception:
                pass
        result = execute_file_watch(
            params.get("path", ""),
            recursive=bool(params.get("recursive", False)),
            include_hidden=bool(params.get("include_hidden", False)),
            previous_snapshot=previous_snapshot,
            app_config=params.get("_app_config"),
        )
        if used_stored_baseline:
            result["used_stored_baseline"] = True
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
