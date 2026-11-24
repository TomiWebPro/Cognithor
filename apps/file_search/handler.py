from __future__ import annotations

import fnmatch
import os
from typing import Optional

from apps._lib.fs import format_size
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

# Issue #065: tab params are persisted and the interface rebuilt every turn,
# so store only the match preview the renderer actually shows.
_PERSIST_MATCH_CAP = 20


def _compact_result_for_tab_params(result: dict) -> dict:
    """Return a persistence-safe copy of a search result (issue #065).

    Keep outcome metadata and a preview matching the interface render budget;
    record what was dropped so the human reading the rebuilt tab can see that
    stored state is compacted rather than assuming the matches are gone.
    """
    stored = {k: v for k, v in result.items() if not k.startswith("_")}
    matches = stored.get("matches")
    if isinstance(matches, list) and len(matches) > _PERSIST_MATCH_CAP:
        stored["matches"] = matches[:_PERSIST_MATCH_CAP]
        stored["matches_omitted"] = len(matches) - _PERSIST_MATCH_CAP
        stored["params_compacted"] = True
    return stored


def _has_glob_chars(query: str) -> bool:
    return any(c in query for c in "*?[")


def _name_matches(name: str, query: str, case_sensitive: bool) -> bool:
    if not case_sensitive:
        name = name.lower()
        query = query.lower()
    if _has_glob_chars(query):
        return fnmatch.fnmatchcase(name, query)
    return query in name


def execute_file_search(
    query: str,
    path: str = ".",
    max_results: int = 50,
    case_sensitive: bool = False,
    max_scanned_entries: int = 20000,
    app_config: Optional[dict] = None,
) -> dict:
    query = (query or "").strip()
    if not query:
        return {"success": False, "error": "query is required"}

    try:
        max_results = int(max_results)
    except (TypeError, ValueError):
        max_results = 50
    if max_results < 1:
        max_results = 50
    try:
        max_scanned_entries = int(max_scanned_entries)
    except (TypeError, ValueError):
        max_scanned_entries = 20000
    if max_scanned_entries < 1:
        max_scanned_entries = 20000

    try:
        root = resolve_fs_path(
            path or ".",
            app_config=app_config,
            default=".",
            must_exist=True,
            expect="dir",
        )
    except Exception as e:
        return path_error_result(e, path or ".")

    matches: list[dict] = []
    total = 0
    truncated = False
    scanned_entries = 0
    scan_truncated = False

    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        dirnames.sort(key=str.lower)
        for name in filenames:
            scanned_entries += 1
            if scanned_entries > max_scanned_entries:
                scan_truncated = True
                truncated = True
                break
            if _name_matches(name, query, case_sensitive):
                total += 1
                if len(matches) >= max_results:
                    truncated = True
                    continue
                fp = os.path.join(dirpath, name)
                try:
                    size = os.path.getsize(fp)
                    # Keep raw data only; display strings are derived by the
                    # interface renderer (issue #030) so persisted tab params
                    # and past actions stay compact.
                    matches.append({
                        "path": fp,
                        "name": name,
                        "type": "file",
                        "size": size,
                    })
                except OSError:
                    # Minimal marker instead of a formatted string so the
                    # renderer can still show "?" for an unreadable size.
                    matches.append({
                        "path": fp,
                        "name": name,
                        "type": "file",
                        "size": 0,
                        "size_unknown": True,
                    })
        if scan_truncated:
            break
        for name in dirnames:
            scanned_entries += 1
            if scanned_entries > max_scanned_entries:
                scan_truncated = True
                truncated = True
                break
            if _name_matches(name, query, case_sensitive):
                total += 1
                if len(matches) >= max_results:
                    truncated = True
                    continue
                dp = os.path.join(dirpath, name)
                matches.append({
                    "path": dp,
                    "name": name,
                    "type": "dir",
                    "size": 0,
                })
        if scan_truncated:
            break

    matches.sort(key=lambda m: m["path"].lower())

    result = {
        "success": True,
        "query": query,
        "search_root": root,
        "matches": matches,
        "match_count": total,
        "returned_count": len(matches),
        "truncated": truncated,
        "scan_truncated": scan_truncated,
        "scanned_entries": scanned_entries,
        "case_sensitive": bool(case_sensitive),
    }
    plural = "match" if total == 1 else "matches"
    result["past_action_summary"] = (
        f"Searched '{query}' in {root} -> {total} {plural}"
        + (" (truncated)" if truncated else "")
    )
    return result


def generate_file_search_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    label = f" ({tab_label})" if tab_label else ""
    lines = [
        f"[file_search]{label}",
        "  Status: Open",
        "",
    ]

    if result is None:
        result = params.get("result") or params.get("last_result")

    query = params.get("query", "")
    if query:
        lines.append(f"  Query: {query}" + (" (case-sensitive)" if params.get("case_sensitive") else ""))
        lines.append(f"  Root: {os.path.abspath(os.path.expanduser(params.get('path', '.')))}")

    if result and result.get("success"):
        if not query:
            lines.append(f"  Query: {result.get('query', '')}" + (" (case-sensitive)" if result.get("case_sensitive") else ""))
            lines.append(f"  Root: {result.get('search_root', '')}")
        lines.append(f"  Matches: {result.get('match_count', 0)}")
        if result.get("truncated"):
            lines.append(f"  (showing first {result.get('returned_count', len(result.get('matches', [])))})")
        if result.get("scan_truncated"):
            lines.append(f"  (scan stopped early at {result.get('scanned_entries', 0)} entries)")
        lines.append("")
        matches = result.get("matches", [])
        shown = matches[:20]
        for m in shown:
            ic = "+" if m.get("type") == "dir" else " "
            if "size_formatted" in m:  # legacy stored result (#030)
                size_str = m["size_formatted"]
            elif m.get("size_unknown"):
                size_str = "?"
            elif m.get("type") == "dir":
                size_str = "-"
            else:
                size_str = format_size(m.get("size", 0))
            lines.append(f"  [{ic}] {m.get('path', '')}  ({size_str})")
        # Issue #065: matches beyond the render budget are dropped from
        # persisted params; `matches_omitted` keeps the count observable.
        try:
            omitted = int(result.get("matches_omitted") or 0)
        except (TypeError, ValueError):
            omitted = 0
        omitted += max(0, len(matches) - len(shown))
        if omitted:
            lines.append(f"  ... and {omitted} more matches")
        if result.get("params_compacted"):
            lines.append("  (stored result compacted for tab params; re-run execute for full detail)")
    elif result:
        lines.append(f"  Error: {result.get('error', 'Unknown error')}")
    else:
        lines.append("  Not executed yet. Run execute with {\"query\": \"...\"} to search.")

    return "\n".join(lines)


class FileSearchHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        return generate_file_search_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        result = execute_file_search(
            params.get("query", ""),
            path=params.get("path", "."),
            max_results=params.get("max_results", 50),
            case_sensitive=params.get("case_sensitive", False),
            max_scanned_entries=params.get("max_scanned_entries", 20000),
            app_config=params.get("_app_config"),
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = _compact_result_for_tab_params(result)
            result["_update_tabs"] = [
                {
                    "app_id": "file_search",
                    "tab_label": tab_label,
                    "params": {"result": stored},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            found = result.get("match_count", 0)
            plural = "match" if found == 1 else "matches"
            return (f"Searched '{result.get('query')}' in {result.get('search_root')} "
                    f"-> {found} {plural}")
        return f"File search failed: {result.get('error', 'unknown error')}"