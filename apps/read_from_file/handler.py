from __future__ import annotations

import json
import os
import re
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


# Default window = whole file up to the hard cap (editor semantics:
# opening a file loads it). The 256KB huge-file gate still asks first
# for very large files; start_line/end_line select sections on purpose.
_MAX_CONTENT_CHARS = 512_000
_HARD_MAX_CONTENT_CHARS = 512_000
# The past-action row is the only channel a read result reaches the model on
# later turns (compact_for_past_action keeps past_action_summary but drops
# `content`, capped at 1000 chars). Keep the summary under that cap while
# carrying a single-line preview of the text that was just read.
_SUMMARY_MAX_CHARS = 1000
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
# Huge-file gate: past this size a blind default-window read puts a slice of
# a giant file on screen without the agent having chosen that part. The
# execute is refused with size/line counts and a bounded code outline so
# the agent can decide: re-run with start_line/end_line (view a section)
# or confirm_large=true (load the default window anyway). An explicit
# window (offset/max_chars/start_line) already expresses that choice and
# bypasses the gate.
_HUGE_FILE_BYTES = 256 * 1024
_HUGE_SCAN_MAX_LINES = 300_000
_HUGE_SCAN_MAX_CHARS = 64 * 1024 * 1024
_HUGE_OUTLINE_MAX = 40

_OUTLINE_RE = re.compile(
    r"^\s*(?:async\s+)?(?:def|class|function|interface|struct|enum|impl|fn|pub|"
    r"export|public|private|protected|static|final|abstract|module|package|type)\b"
)


def _default_max_content_chars() -> int:
    """Default read window; overridable via env for controlled Q33 sweeps."""
    raw = os.environ.get("COGNITHOR_READ_DEFAULT_MAX_CHARS", "").strip()
    if raw:
        val = _coerce_non_negative_int(raw, _MAX_CONTENT_CHARS)
        if val > 0:
            return min(val, _HARD_MAX_CONTENT_CHARS)
    return _MAX_CONTENT_CHARS


def _coerce_non_negative_int(value, default: int = 0) -> int:
    try:
        iv = int(value)
    except (TypeError, ValueError):
        return default
    return iv if iv >= 0 else default


def _truthy(value) -> bool:
    return value is True or value == 1 or (
        isinstance(value, str) and value.strip().lower() in ("true", "yes", "1")
    )


def _line_start_offset(resolved: str, line_no: int) -> int:
    """Char offset where 1-based ``line_no`` begins (EOF offset if past end).

    Chunked scan counting newlines (C-speed ``str.count``); never holds
    more than one chunk, preserving the issue #086 memory bound.
    """
    remaining = max(0, line_no - 1)
    offset = 0
    with open(resolved, "r", encoding="utf-8", errors="replace") as f:
        while remaining > 0:
            chunk = f.read(_READ_CHUNK_CHARS)
            if not chunk:
                break
            nl = chunk.count("\n")
            if nl < remaining:
                remaining -= nl
                offset += len(chunk)
                continue
            idx = -1
            for _ in range(remaining):
                idx = chunk.index("\n", idx + 1)
            offset += idx + 1
            remaining = 0
    return offset


def _scan_huge_preview(resolved: str) -> dict:
    """Bounded scan for the huge-file gate: exact counts (within the scan
    cap) plus a code outline so the agent can decide what part to view."""
    outline = []
    line_count = 0
    char_count = 0
    scan_truncated = False
    with open(resolved, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line_count += 1
            char_count += len(line)
            if len(outline) < _HUGE_OUTLINE_MAX and _OUTLINE_RE.match(line):
                outline.append({"line": line_count, "text": line.strip()[:80]})
            if line_count >= _HUGE_SCAN_MAX_LINES or char_count >= _HUGE_SCAN_MAX_CHARS:
                scan_truncated = True
                break
    return {
        "line_count": line_count,
        "char_count": char_count,
        "scan_truncated": scan_truncated,
        "outline": outline,
    }


def _requested_file_path(params: dict) -> str:
    """The file the model asked for, under any accepted key.

    The file apps historically required ``filePath`` while sibling apps
    (``list_directory``, ``code_grep``, ...) take ``path``.  A model that
    generalizes the sibling schema had its correct path silently dropped and
    the handler fell back to the process cwd (E4d: 102/102 failed executes
    carried the right absolute path under ``path``).  Accept the common aliases; callers
    must still reject a missing path instead of running on "".
    """
    for key in ("filePath", "path", "file_path", "filename", "file"):
        value = params.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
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
    for key in ("offset", "max_chars", "start_line", "end_line", "confirm_large"):
        if key in params and params[key] not in (None, ""):
            tab_params[key] = params[key]
    return tab_params


def _derived_tab_label(resolved_path: str) -> str:
    """Stable, per-file tab label: workspace-relative path when possible."""
    p = Path(resolved_path)
    try:
        label = str(p.relative_to(Path.cwd().resolve()))
    except ValueError:
        label = p.name
    return label[:120] or p.name[:120]


def _coerce_tab_params(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _row_field(row, key: str):
    if isinstance(row, dict):
        return row.get(key)
    return getattr(row, key, None)


def _tab_shown_file(raw_params) -> Optional[str]:
    """Resolved path a read tab currently shows, or None if it shows nothing."""
    params = _coerce_tab_params(raw_params)
    fp = _requested_file_path(params)
    if not fp:
        stored = params.get("result")
        if isinstance(stored, dict):
            fp = stored.get("path") or ""
    return os.path.realpath(fp) if fp else None


def _tab_has_result(raw_params) -> bool:
    return bool(_coerce_tab_params(raw_params).get("result"))


def execute_read_file(
    file_path: str,
    app_config: Optional[dict] = None,
    offset: int = 0,
    max_chars: Optional[int] = None,
    start_line: Optional[int] = None,
    end_line: Optional[int] = None,
    confirm_large: bool = False,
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
        default_max = _default_max_content_chars()
        req_max = default_max if max_chars is None else _coerce_non_negative_int(max_chars, default_max)
        if req_max <= 0:
            req_max = default_max
        req_max = min(req_max, _HARD_MAX_CONTENT_CHARS)
        start_line = _coerce_non_negative_int(start_line, 0) if start_line is not None else 0
        end_line = _coerce_non_negative_int(end_line, 0) if end_line is not None else 0
        if start_line and end_line and end_line < start_line:
            return {
                "success": False,
                "error": f"end_line ({end_line}) must be >= start_line ({start_line})",
                "path": resolved,
                "past_action_summary": f"read_from_file denied: end_line < start_line for {resolved}",
            }
        explicit_window = bool(offset or max_chars is not None or start_line or end_line)
        if size > _HUGE_FILE_BYTES and not _truthy(confirm_large) and not explicit_window:
            preview = _scan_huge_preview(resolved)
            outline_txt = "; ".join(
                f"L{e['line']}: {e['text']}" for e in preview["outline"]
            ) or "(no defs/classes found)"
            counts = (
                f"{preview['line_count']} lines, {preview['char_count']} chars"
                + (" (scan capped)" if preview["scan_truncated"] else "")
            )
            return {
                "success": False,
                "error": (
                    f"File is huge ({format_size(size)}, {counts}). Not loaded onto "
                    f"the screen blind. Outline: {outline_txt}. Re-run with "
                    f"start_line/end_line to view a section, or confirm_large=true "
                    f"to load the first {req_max} chars anyway."
                ),
                "path": resolved,
                "size": size,
                "size_formatted": format_size(size),
                "line_count": preview["line_count"],
                "char_count": preview["char_count"],
                "scan_truncated": preview["scan_truncated"],
                "outline": preview["outline"],
                "requires_confirmation": True,
                "past_action_summary": (
                    f"read_from_file gated huge file {resolved} "
                    f"({format_size(size)}, {preview['line_count']} lines): "
                    f"confirm_large or a line range required"
                ),
            }
        # Agent-selected line range resolves to a char window; end_line
        # caps the window at that line's end.
        line_window_end = None
        if start_line:
            offset = _line_start_offset(resolved, start_line)
        if end_line:
            line_window_end = _line_start_offset(resolved, end_line + 1)

        # Issue #086: stream the file in bounded chunks so a small windowed read
        # never allocates the full decoded string. Totals are counted
        # incrementally (still exact) while only the requested window is kept;
        # peak memory stays O(window + one chunk) regardless of file size.
        window_parts: list[str] = []
        total_chars = 0
        line_count = 0
        last_char = ""
        window_end = offset + req_max
        if line_window_end is not None:
            window_end = min(window_end, line_window_end)
        window_start_line = None
        with open(resolved, "r", encoding="utf-8", errors="replace") as f:
            while True:
                chunk = f.read(_READ_CHUNK_CHARS)
                if not chunk:
                    break
                chunk_start = total_chars
                total_chars += len(chunk)
                chunk_newlines_before = line_count
                line_count += chunk.count("\n")
                last_char = chunk[-1]
                if chunk_start < window_end:
                    take_start = max(offset, chunk_start)
                    take_end = min(window_end, chunk_start + len(chunk))
                    if take_start < take_end:
                        if window_start_line is None:
                            window_start_line = (
                                chunk_newlines_before
                                + chunk[:take_start - chunk_start].count("\n")
                                + 1
                            )
                        window_parts.append(chunk[take_start - chunk_start:take_end - chunk_start])
        if last_char and last_char != "\n":
            line_count += 1
        window = "".join(window_parts)
        window_truncated = (offset + len(window)) < total_chars

        content = window
        # The truncation marker means "the char cap cut this window". An
        # agent-chosen end_line ending the section is intentional, not a
        # truncation of the requested view.
        cap_truncated = window_truncated and not (
            line_window_end is not None and offset + len(window) >= line_window_end
        )
        if cap_truncated:
            marker = _TRUNC_MARKER
            remaining = max(0, total_chars - (offset + len(window)))
            if remaining:
                marker += f" ({remaining} more chars)"
            content = window + marker

        returned_chars = len(window)
        if window_start_line is None:
            window_start_line = line_count + 1 if window else 1
        window_end_line = window_start_line + window.count("\n")
        if window.endswith("\n") and window_end_line > window_start_line:
            window_end_line -= 1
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
            "window_start_line": window_start_line,
            "window_end_line": window_end_line,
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
        if res.get("window_start_line") is not None and line_count is not None:
            out.append(
                f"  Lines: {res.get('window_start_line')}-{res.get('window_end_line')} "
                f"of {line_count} (execute with start_line/end_line to view another section)"
            )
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
        'Not executed yet. Run execute with {"filePath" (or "path" / "file_path"): "..."} to read the whole file (optional: start_line/end_line or offset/max_chars for a section). Huge files ask for confirm_large or a line range first.',
    )


class ReadFileHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        return generate_read_file_interface(params, tab_label=tab_label)

    def _tab_op_for_execute(self, params: dict, result: dict):
        """Decide open-vs-update for a successful read, per the documented
        contract (core_explanation.md:167-173): one file = one tab.

        - A tab already showing this file is refreshed (paging / re-read).
        - An explicitly model-named tab is honoured (update if open, else open).
        - A pristine opened tab (never executed) receives its first execute.
        - Otherwise a NEW tab is opened for this file. The runner's
          latest-tab label reuse must never silently overwrite a different
          file's tab (the realworld re-read loop: two executes into one
          labelled tab, each erasing the previous file from the world).
        """
        resolved = os.path.realpath(result.get("path") or _requested_file_path(params))
        derived = _derived_tab_label(resolved)
        explicit = params.get("tab_label") or (
            params.get("_tab_label") if params.get("_tab_label_explicit") else None
        )
        agent_id = params.get("agent_id")
        tabs = []
        if agent_id:
            try:
                tabs = self.ctx.list_open_tabs(agent_id) or []
            except Exception:
                tabs = []
        read_tabs = [t for t in tabs if _row_field(t, "app_id") == "read_from_file"]
        if not read_tabs and not agent_id:
            # Direct handler call without dispatch context: keep the legacy
            # labelled-refresh, else open the file's own tab.
            legacy = explicit or params.get("_tab_label")
            if legacy:
                return ("_update_tabs", legacy)
            return ("_open_tabs", derived)
        labels = {_row_field(t, "tab_label") for t in read_tabs}
        for tab in read_tabs:
            if _tab_shown_file(_row_field(tab, "params")) == resolved:
                return ("_update_tabs", _row_field(tab, "tab_label"))
        if explicit:
            return (("_update_tabs", explicit) if explicit in labels
                    else ("_open_tabs", explicit))
        candidate = params.get("_tab_label")
        if candidate:
            for tab in read_tabs:
                if _row_field(tab, "tab_label") == candidate and not _tab_has_result(
                    _row_field(tab, "params")
                ):
                    return ("_update_tabs", candidate)
        if derived in labels:
            return ("_update_tabs", derived)
        return ("_open_tabs", derived)

    def execute(self, params: dict) -> dict:
        file_path = _requested_file_path(params)
        result = execute_read_file(
            file_path,
            app_config=params.get("_app_config"),
            offset=params.get("offset", 0),
            max_chars=params.get("max_chars"),
            start_line=params.get("start_line"),
            end_line=params.get("end_line"),
            confirm_large=_truthy(params.get("confirm_large")),
        )
        tab_op = None
        if result.get("success"):
            tab_op = self._tab_op_for_execute(params, result)
        else:
            # Failure: keep the legacy refresh of an explicitly targeted tab
            # only; never open a new tab for a file that could not be read.
            legacy = params.get("_tab_label") or params.get("tab_label")
            if legacy:
                tab_op = ("_update_tabs", legacy)
        if tab_op:
            op_key, tab_label = tab_op
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            # Persist only a compact excerpt of the preview; the full window is
            # still returned by execute() and shown in this turn's result.
            preview = stored.get("content")
            if isinstance(preview, str) and len(preview) > _MAX_PERSISTED_PREVIEW_CHARS:
                stored["content"] = preview[:_MAX_PERSISTED_PREVIEW_CHARS]
                stored["content_preview_persist_truncated"] = True
            tab_spec = {
                "app_id": "read_from_file",
                "tab_label": tab_label,
                "params": _tab_params_for_result(params, stored),
            }
            result[op_key] = [tab_spec]
            if op_key == "_open_tabs":
                # The open funnel strips ``result`` from params as
                # forged-seeding protection (strip_open_forged_params), so a
                # bare _open_tabs would create an empty tab. The funnel
                # processes _open_tabs before _update_tabs in the same call,
                # so emitting both lands the content via the sanctioned
                # update channel immediately after opening.
                result["_update_tabs"] = [dict(tab_spec)]
        return result
