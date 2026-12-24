from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from apps._lib.fs import format_size
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler


# Issue #182: local stand-in for the gate-owned apps/_lib/path_guard.py
# service-path deny-list (sqlite_query carries the same copy).
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DENIED_DIRS = ("data", ".git")
_DENIED_FILE_NAMES = frozenset({
    "endpoint_config.json", "cognithor.db", "cognithor_logs.db",
    ".env", ".git-credentials", ".netrc", "id_rsa", "id_ed25519",
})
_DENIED_SUFFIXES = (".pem", ".key", ".p12", ".pfx")


def _service_path_error(resolved: str) -> Optional[str]:
    """Return an observable policy error for service-owned paths (issue #182)."""
    try:
        real = os.path.realpath(resolved)
        path = Path(real)
        denied = False
        for name in _DENIED_DIRS:
            denied_dir = (_PROJECT_ROOT / name).resolve()
            if path == denied_dir or denied_dir in path.parents:
                denied = True
                break
        lc_name = path.name.lower()
        if lc_name in _DENIED_FILE_NAMES or lc_name.endswith(_DENIED_SUFFIXES):
            denied = True
        if not denied:
            return None
    except Exception:
        return None
    return "Service configuration paths are not accessible to apps (issue #182)"


_MAX_CONTENT_CHARS = 16000
_HARD_MAX_CONTENT_CHARS = 128000
# The past-action row is the only channel a read result reaches the model on
# later turns (compact_for_past_action keeps past_action_summary but drops
# `content`, capped at 300 chars). Keep the summary under that cap while
# carrying a single-line preview of the text that was just read.
_SUMMARY_MAX_CHARS = 280
_SUMMARY_PREVIEW_MIN = 20
# The execute result may carry the full windowed preview, and the copy
# persisted into tab params is what the agent sees on later turns - so it gets
# the same hard bound instead of a short excerpt. Metadata (char/line counts,
# size) always stays accurate. The tab-params byte cap in AppTabManager bounds
# the absolute worst case.
_MAX_PERSISTED_PREVIEW_CHARS = _HARD_MAX_CONTENT_CHARS
_TRUNC_MARKER = "\n... [truncated]"
# Issue #086: read in bounded character chunks instead of materializing the
# whole decoded file. Text mode preserves decoding + universal-newline
# semantics, so char/line counts and offsets stay exact.
_READ_CHUNK_CHARS = 8192


def _coerce_non_negative_int(value, default: int = 0) -> int:
    try:
        iv = int(value)
    except (TypeError, ValueError):
        return default
    return iv if iv >= 0 else default


def _requested_file_path(params: dict) -> str:
    """The file the model asked for, under either accepted key.

    The file apps historically required ``filePath`` while sibling apps
    (``list_directory``, ``code_grep``, ...) take ``path``.  A model that
    generalizes the sibling schema had its correct path silently dropped and
    the handler fell back to the process cwd (E4d: 102/102 failed executes
    carried the right absolute path under ``path``).  Accept both; callers
    must still reject a missing path instead of running on "".
    """
    for key in ("filePath", "path", "file_path"):
        value = params.get(key)
        if value not in (None, ""):
            return value
    return ""


def _tab_params_for_result(params: dict, stored: dict) -> dict:
    """Keep the request context alongside the compact result (issue #072).

    Only small paging inputs are carried over; the (already capped) preview
    lives in ``stored["content"]`` and is not duplicated here. A shared
    primitive in ``apps/_lib/`` is requested in ``proposals/_lib-requests.md``;
    builders may not edit ``_lib``.
    """
    tab_params = {"result": stored}
    file_path = _requested_file_path(params)
    if file_path not in (None, ""):
        tab_params["filePath"] = file_path
    for key in ("offset", "max_chars"):
        if key in params and params[key] not in (None, ""):
            tab_params[key] = params[key]
    return tab_params


def execute_read_file(
    file_path: str,
    app_config: Optional[dict] = None,
    offset: int = 0,
    max_chars: Optional[int] = None,
) -> dict:
    if file_path in (None, ""):
        # E4d: an absent path used to resolve to the process cwd and surface
        # "Is a directory: <cwd>", a misleading error the model then looped
        # on.  Say what is actually missing instead.
        return {
            "success": False,
            "error": "missing required parameter: filePath (path and file_path are accepted as aliases)",
            "path": "",
            "past_action_summary": "read_from_file denied: filePath is required",
        }
    try:
        resolved = resolve_fs_path(
            file_path,
            app_config=app_config,
            default="",
            must_exist=True,
            expect="file",
        )
        service_error = _service_path_error(resolved)
        if service_error:
            return {
                "success": False,
                "error": service_error,
                "path": resolved,
                "past_action_summary": f"read_from_file denied: {service_error}",
            }
        size = os.path.getsize(resolved)
        offset = _coerce_non_negative_int(offset, 0)
        req_max = _MAX_CONTENT_CHARS if max_chars is None else _coerce_non_negative_int(max_chars, _MAX_CONTENT_CHARS)
        if req_max <= 0:
            req_max = _MAX_CONTENT_CHARS
        req_max = min(req_max, _HARD_MAX_CONTENT_CHARS)

        # Issue #086: stream the file in bounded chunks so a small windowed read
        # never allocates the full decoded string. Totals are counted
        # incrementally (still exact) while only the requested window is kept;
        # peak memory stays O(window + one chunk) regardless of file size.
        window_parts: list[str] = []
        total_chars = 0
        line_count = 0
        last_char = ""
        window_end = offset + req_max
        with open(resolved, "r", encoding="utf-8", errors="replace") as f:
            while True:
                chunk = f.read(_READ_CHUNK_CHARS)
                if not chunk:
                    break
                chunk_start = total_chars
                total_chars += len(chunk)
                line_count += chunk.count("\n")
                last_char = chunk[-1]
                if chunk_start < window_end:
                    take_start = max(offset, chunk_start)
                    take_end = min(window_end, chunk_start + len(chunk))
                    if take_start < take_end:
                        window_parts.append(chunk[take_start - chunk_start:take_end - chunk_start])
        if last_char and last_char != "\n":
            line_count += 1
        window = "".join(window_parts)
        window_truncated = (offset + len(window)) < total_chars

        content = window
        if window_truncated:
            marker = _TRUNC_MARKER
            remaining = max(0, total_chars - (offset + len(window)))
            if remaining:
                marker += f" ({remaining} more chars)"
            content = window + marker

        returned_chars = len(window)
        result = {
            "success": True,
            "path": resolved,
            "content": content,
            "size": size,
            "size_formatted": format_size(size),
            "line_count": line_count,
            "char_count": total_chars,
            "offset": offset,
            "returned_chars": returned_chars,
            "max_chars": req_max,
            "truncated": window_truncated,
            "content_truncated": window_truncated,
        }
        window_info = f"offset {offset}, {returned_chars}/{total_chars} chars"
        summary = (
            f"Read {result['path']} ({result['size_formatted']}, {line_count} lines, {window_info}"
            + (", truncated" if window_truncated else "") + ")"
        )
        # Q17 (2026-12-21): the read tab body is compacted/hidden first when the
        # context budget binds, and the past-action row kept only this line, so
        # freshly read content could vanish from the world before the next
        # turn and the agent re-read the same file in a loop. Preview the
        # window (whitespace-collapsed, bounded) the way list_directory
        # previews its entry names (9fe4b23).
        preview_budget = _SUMMARY_MAX_CHARS - len(summary) - 2
        if preview_budget > _SUMMARY_PREVIEW_MIN and window:
            collapsed = " ".join(window[: max(400, preview_budget * 4)].split())
            if len(collapsed) > preview_budget:
                collapsed = collapsed[: preview_budget - 3].rstrip() + "..."
            if collapsed:
                summary += f": {collapsed}"
        result["past_action_summary"] = summary
        return result
    except FileNotFoundError as e:
        return {"success": False, "error": f"File not found: {e}", "path": str(file_path)}
    except PermissionError as e:
        return {"success": False, "error": f"Permission denied: {e}", "path": str(file_path)}
    except IsADirectoryError as e:
        return {"success": False, "error": f"Is a directory: {e}", "path": str(file_path)}
    except Exception as e:
        return path_error_result(e, file_path)


def generate_read_file_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    from apps._lib.interface import build_interface, tab_result

    if result is None:
        result = tab_result(params)

    # Prefer the explicit request field; fall back to the result path so tabs
    # persisted before issue #072 still render a target.
    file_path = _requested_file_path(params) or (result or {}).get("path", "")
    # Issue #473: cap the display; execute keeps the full value.
    from apps._lib.output import truncate_text as _truncate_text
    req = f"  Requested file: {_truncate_text(str(file_path), max_chars=200, marker='...')[0]}" if file_path else ""
    extra = []
    off = params.get("offset")
    mx = params.get("max_chars")
    if off not in (None, "", 0, "0"):
        extra.append(f"offset={off}")
    if mx not in (None, ""):
        extra.append(f"max_chars={mx}")
    if req and extra:
        req += f" ({', '.join(extra)})"
    request_lines = [req] if req else []

    def success_lines(res: dict):
        content = res.get("content", res.get("content_preview", ""))
        total_chars = res.get("char_count", len(content))
        returned_chars = res.get("returned_chars", len(content))
        offset = res.get("offset", 0)
        line_count = res.get("line_count")
        path = res.get("path", file_path)
        size_fmt = res.get("size_formatted", format_size(res.get("size", total_chars)))
        out = [f"  File: {path}"]
        meta = f"  Size: {size_fmt} ({res.get('size', total_chars)} bytes)"
        if line_count is not None:
            meta += f", {line_count} lines"
        meta += f", showing chars {offset}-{offset + returned_chars} of {total_chars}"
        if res.get("truncated") or res.get("content_truncated"):
            meta += " (truncated)"
        out.append(meta)
        if res.get("content_preview_persist_truncated"):
            out.append(
                f"  (preview capped to {_MAX_PERSISTED_PREVIEW_CHARS} chars for storage; "
                "re-run execute to refresh a longer window)"
            )
        if res.get("truncated") or res.get("content_truncated"):
            next_off = offset + returned_chars
            if next_off < total_chars:
                out.append(f"  Next: execute with offset={next_off} to continue reading.")
        out.append("")
        # Issue #438: a past-EOF window is not an empty file — say where
        # the file actually ends instead of rendering a misleading marker.
        if content:
            out.append(content)
        elif total_chars == 0:
            out.append("  (empty file)")
        else:
            out.append(f"  (no content at offset {offset} — past EOF of {total_chars} "
                       f"chars; re-run with offset <= {max(0, total_chars - 1)})")
        return out

    return build_interface(
        "read_from_file",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"filePath" (or "path" / "file_path"): "...", "offset": 0, "max_chars": 16000} to read.',
    )


class ReadFileHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        return generate_read_file_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        file_path = _requested_file_path(params)
        result = execute_read_file(
            file_path,
            app_config=params.get("_app_config"),
            offset=params.get("offset", 0),
            max_chars=params.get("max_chars"),
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            # Persist only a compact excerpt of the preview; the full window is
            # still returned by execute() and shown in this turn's result.
            preview = stored.get("content")
            if isinstance(preview, str) and len(preview) > _MAX_PERSISTED_PREVIEW_CHARS:
                stored["content"] = preview[:_MAX_PERSISTED_PREVIEW_CHARS]
                stored["content_preview_persist_truncated"] = True
            result["_update_tabs"] = [
                {
                    "app_id": "read_from_file",
                    "tab_label": tab_label,
                    "params": _tab_params_for_result(params, stored),
                }
            ]
        return result
