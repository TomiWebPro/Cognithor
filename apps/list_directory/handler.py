from __future__ import annotations

import os
from typing import Optional

from apps._lib.fs import format_size
from apps._lib.path_guard import (PathAccessError, path_error_result, resolve_fs_path,
                                  service_path_error)
from core.app.app_manager import AppHandler
from apps._lib.output import mark_truncated

DEFAULT_LIMIT = 5000
MAX_LIMIT = 5000

# Issue #274: the model-supplied path is re-rendered verbatim on every
# rebuild. Cap the echoed line; the full value stays in params/result.
_MAX_REQUEST_LINE = 200

# P1b: these are HIGH CEILINGS for outrageous listings, not tight caps on
# ordinary work. E11a3b: with an ordinary 10-file directory the target (10th)
# name was hidden in BOTH channels (the summary previewed 8 names, the tab
# showed 5 rows) and recall was 0/5 - while the past-action row itself was
# kept (window 200, 69 rows, 0 evicted; E11a3 at 2 files recalled 5/5).
# The listing is already bounded (MAX_LIMIT entries, 40-char names), so the
# summary carries every returned name and the tab renders everything the
# tab params persist (50 entries).
_TAB_DISPLAY_ENTRIES = 200     # = the tab-params persist cap (_tab_params_for_result)


def _req_line(value) -> str:
    text = str(value or "")
    if len(text) <= _MAX_REQUEST_LINE:
        return text
    return text[:_MAX_REQUEST_LINE] + f"... ({len(text)} chars)"


def _tab_params_for_result(params: dict, result: dict) -> dict:
    """Keep the requested path alongside a compact result (issue #072).

    Internal ``_`` keys (including the self-referential ``_update_tabs``) are
    dropped from the persisted copy. A shared primitive in ``apps/_lib/`` is
    requested in ``proposals/_lib-requests.md``; builders may not edit ``_lib``.
    """
    stored = {k: v for k, v in result.items() if not k.startswith("_")}
    entries = stored.get("entries")
    if isinstance(entries, list) and len(entries) > _TAB_DISPLAY_ENTRIES:
        stored["entries"] = entries[:_TAB_DISPLAY_ENTRIES]
        stored["entries_omitted"] = len(entries) - _TAB_DISPLAY_ENTRIES
        stored["params_compacted"] = True
    tab_params = {"result": stored}
    path = params.get("path")
    if path not in (None, ""):
        tab_params["path"] = path
    return tab_params


def execute_list_directory(
    path: str,
    offset: int = 0,
    limit: int = DEFAULT_LIMIT,
    app_config: Optional[dict] = None,
) -> dict:
    try:
        resolved = resolve_fs_path(
            path,
            app_config=app_config,
            default=".",
            must_exist=True,
            expect="dir",
        )
        # Issues #182/#483: deny service-owned paths (data/, .git/, key
        # material) — metadata enumeration must not reveal them either.
        _denied = service_path_error(resolved)
        if _denied:
            return path_error_result(PathAccessError(_denied), path)
        try:
            offset = max(0, int(offset))
        except (TypeError, ValueError):
            offset = 0
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = DEFAULT_LIMIT
        limit = max(1, min(limit, MAX_LIMIT))

        entries = []
        total_size = 0
        dir_count = 0
        file_count = 0

        # Issues #182/#483: skip denied children so listing "." cannot leak
        # service paths/names either.
        with os.scandir(resolved) as it:
            for entry in sorted(it, key=lambda e: (not e.is_dir(), e.name.lower())):
                if service_path_error(os.path.join(resolved, entry.name)):
                    continue
                try:
                    is_dir = entry.is_dir()
                    is_file = entry.is_file()
                    size = entry.stat().st_size if is_file else 0
                    total_size += size
                    if is_dir:
                        dir_count += 1
                    elif is_file:
                        file_count += 1

                    # Keep only raw data in the persisted result. Display-only
                    # strings are derived at render time (issue #030) so the
                    # stored tab params / past actions stay compact.
                    entries.append({
                        "name": entry.name,
                        "type": "dir" if is_dir else "file" if is_file else "other",
                        "size": size,
                    })
                except OSError:
                    entries.append({
                        "name": entry.name,
                        "type": "unknown",
                        "size": 0,
                    })

        entry_count = len(entries)
        sliced = entries[offset: offset + limit]
        returned_count = len(sliced)
        truncated = offset + returned_count < entry_count
        next_offset = offset + returned_count if truncated else None

        result = {
            "success": True,
            "path": resolved,
            "entries": sliced,
            "entry_count": entry_count,
            "dir_count": dir_count,
            "file_count": file_count,
            "total_size": total_size,
            "offset": offset,
            "limit": limit,
            "returned_count": returned_count,
            "truncated": truncated,
        }
        if truncated:
            result["next_offset"] = next_offset
            result["omitted_count"] = entry_count - (offset + returned_count)
        # The past-action row is the only channel a non-tab execute result
        # reaches the model on the next turn: compact_for_past_action keeps
        # `past_action_summary` but drops `entries`. Without the names a
        # successful listing is unusable and the model re-runs the identical
        # call until the repeat guard stalls it (probe 2026-12-16: 12/12
        # executes carried names, 0/12 past-action summaries did).
        # P1b: every returned name, no fixed count or char budget - the slice is
        # already bounded (MAX_LIMIT=200 entries, 40-char names) and a fixed
        # 8-name preview hid the 10th file of an ordinary directory.
        names = []
        for entry in sliced:
            name = str(entry.get("name") or "")
            names.append(name if len(name) <= 40 else name[:37] + "...")
        omitted = entry_count - len(names)
        preview = ", ".join(names)
        if omitted > 0:
            preview += f", +{omitted} more"
        result["past_action_summary"] = mark_truncated(
            f"Listed {resolved}: {entry_count} entries "
            f"({dir_count} dirs, {file_count} files), "
            f"returned {returned_count}"
            + (f": {preview}" if preview else ""), truncated
        )
        return result
    except PermissionError as e:
        return {"success": False, "error": f"Permission denied: {e}", "path": str(path)}
    except FileNotFoundError as e:
        return {"success": False, "error": f"Path not found: {e}", "path": str(path)}
    except NotADirectoryError as e:
        return {"success": False, "error": f"Not a directory: {e}", "path": str(path)}
    except Exception as e:
        return path_error_result(e, path)


def generate_list_directory_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    from apps._lib.interface import build_interface, tab_result

    if result is None:
        result = tab_result(params)

    # Prefer the explicit request field; fall back to the result path so tabs
    # persisted before issue #072 still render a target.
    path = params.get("path") or (result or {}).get("path", "")
    request_lines = [f"  Requested path: {_req_line(path)}"] if path else []

    def success_lines(res: dict):
        out = [
            f"  Path: {res.get('path', path)}",
            f"  Entries: {res.get('entry_count', 0)} ({res.get('dir_count', 0)} dirs, {res.get('file_count', 0)} files)",
            # Derive display strings from raw fields; fall back to the legacy
            # stored field for results persisted before issue #030.
            f"  Total size: {res.get('total_size_formatted', format_size(res.get('total_size', 0)))}",
        ]
        returned = res.get("returned_count", len(res.get("entries", [])))
        offset = res.get("offset", 0)
        if res.get("truncated"):
            total = res.get("entry_count", 0)
            start = offset + 1 if returned else offset
            end = offset + returned
            out.append(f"  Showing: {start}-{end} of {total} (truncated)")
        else:
            out.append(f"  Showing: {returned} of {res.get('entry_count', returned)}")
        out.append("")
        entries = res.get("entries", [])
        for entry in entries[:_TAB_DISPLAY_ENTRIES]:
            etype = entry.get("type")
            ic = "+" if etype == "dir" else " " if etype == "file" else "?"
            name = entry.get("name", "")
            if "size_formatted" in entry:  # legacy stored result (#030)
                size_str = entry["size_formatted"]
            elif etype == "file":
                size_str = format_size(entry.get("size", 0))
            elif etype == "unknown":
                size_str = "?"
            else:
                size_str = "-"
            out.append(f"  [{ic}] {name:<30} {size_str:>10}")
        if len(entries) > _TAB_DISPLAY_ENTRIES:
            out.append(f"  ... and {len(entries) - _TAB_DISPLAY_ENTRIES} "
                       f"more entries in this slice")
        if res.get("truncated") and res.get("next_offset") is not None:
            out.append(f"  Next slice: run execute with offset={res.get('next_offset')} (limit={res.get('limit', DEFAULT_LIMIT)})")
        return out

    return build_interface(
        "list_directory",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"path": "..."} to list.',
    )


class ListDirectoryHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        return generate_list_directory_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        path = params.get("path", "")
        offset = params.get("offset", 0)
        limit = params.get("limit", DEFAULT_LIMIT)
        result = execute_list_directory(
            path, offset=offset, limit=limit, app_config=params.get("_app_config")
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            result["_update_tabs"] = [
                {
                    "app_id": "list_directory",
                    "tab_label": tab_label,
                    "params": _tab_params_for_result(params, result),
                }
            ]
        return result
