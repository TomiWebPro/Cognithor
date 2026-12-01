from __future__ import annotations

import csv
import os
import re
import signal
import threading
import time
from pathlib import Path
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

# Issue #338: local stand-in for the gate-owned apps/_lib/path_guard.py
# service-path deny-list (#182). A CSV preview must not become an alternate
# reader for the JWT signing-key store, even when fs_allow_roots includes it.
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


_DEFAULT_HEAD = 10
_HARD_HEAD = 100
_DEFAULT_MAX_CHARS = 8000
_HARD_MAX_CHARS = 40000
_DEFAULT_SCAN = 5000
_HARD_SCAN = 50000
_DEFAULT_TIMEOUT = 10
_HARD_TIMEOUT = 60
_CELL_MAX = 200
_INTERFACE_LINES = 48
_PREVIEW_ROWS = 8

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Bounded-regex guards (issue #109): reject catastrophic-backtracking shapes
# before compiling, and check the soft deadline on every row rather than only
# every 512 rows so a single slow filter cell cannot stall the whole scan.
_REGEX_PATTERN_CAP = 500
# #208: local stand-ins for the gate-owned `regex_guard` helper (see
# proposals/_lib-requests.md) — same logic as apps/code_grep/handler.py.
_GROUP_QUANTS = ("+", "*", "{")


def _catastrophic_regex(pattern: str) -> bool:
    """Reject a quantified group whose body also quantifies (nested included)."""
    body_quant: list[bool] = []
    i = 0
    n = len(pattern)
    while i < n:
        ch = pattern[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "[":
            j = i + 1
            if j < n and pattern[j] == "^":
                j += 1
            while j < n:
                if pattern[j] == "\\":
                    j += 2
                    continue
                if pattern[j] == "]":
                    break
                j += 1
            i = j + 1
            continue
        if ch == "(":
            body_quant.append(False)
            i += 1
            continue
        if ch == ")":
            if body_quant:
                inner = body_quant.pop()
                quantified = i + 1 < n and pattern[i + 1] in _GROUP_QUANTS
                if quantified and inner:
                    return True
                if body_quant and (inner or quantified):
                    body_quant[-1] = True
            i += 1
            continue
        if ch in "+*{|" and body_quant:
            body_quant[-1] = True
        i += 1
    return False


class _RegexTimeout(Exception):
    """Internal: raised when the bounded-regex wall-clock budget is exhausted."""


def _raise_regex_timeout(signum, frame):
    raise _RegexTimeout()


def _regex_search(pattern, text, flags: int, deadline: float):
    """`re.search` with a real wall-clock deadline (main thread only)."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _RegexTimeout()
    if threading.current_thread() is not threading.main_thread():
        return re.search(pattern, text, flags)
    old_handler = signal.getsignal(signal.SIGALRM)
    old_timer = signal.getitimer(signal.ITIMER_REAL)
    try:
        signal.signal(signal.SIGALRM, _raise_regex_timeout)
        signal.setitimer(signal.ITIMER_REAL, remaining)
        return re.search(pattern, text, flags)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0.0)
        signal.signal(signal.SIGALRM, old_handler or signal.SIG_DFL)
        if old_timer[0]:
            signal.setitimer(signal.ITIMER_REAL, old_timer[0], old_timer[1])


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray)):
        return f"<{len(value)} bytes>"
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    if len(text) > _CELL_MAX:
        text = truncate_text(text, max_chars=_CELL_MAX)[0]
    return text


def _sniff_delimiter(sample: str) -> str:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except Exception:
        counts = {d: sample.count(d) for d in (",", ";", "\t", "|")}
        best = max(counts, key=counts.get)
        return best if counts[best] else ","


def _column_index(columns: list[str], spec: str) -> Optional[int]:
    spec = (spec or "").strip()
    if not spec:
        return None
    if spec.isdigit():
        idx = int(spec)
        return idx if 0 <= idx < max(len(columns), 1) else None
    lowered = [c.lower() for c in columns]
    if spec.lower() in lowered:
        return lowered.index(spec.lower())
    return None


def _matches(cell: str, value: str, mode: str, compiled=None, deadline: float = 0.0) -> bool:
    if mode == "equals":
        return cell.strip().lower() == value.strip().lower()
    if mode == "regex":
        # Use the pattern compiled once at validation time (cells are already
        # capped to _CELL_MAX chars by _clean_cell), with a hard deadline
        # around the C-level search (#208).
        target = compiled if compiled is not None else value
        return _regex_search(target, cell, 0, deadline) is not None
    return value.lower() in cell.lower()


def execute_csv_table(
    file_path: str,
    head: int = _DEFAULT_HEAD,
    filter_column: str = "",
    filter_value: str = "",
    filter_mode: str = "contains",
    delimiter: str = "",
    has_header: bool = True,
    max_chars: int = _DEFAULT_MAX_CHARS,
    max_scan_rows: int = _DEFAULT_SCAN,
    timeout_seconds: int = _DEFAULT_TIMEOUT,
    agent_id: Optional[str] = None,
    app_config: Optional[dict] = None,
) -> dict:
    if not file_path or not str(file_path).strip():
        return {"success": False, "error": "filePath is required"}

    head = _clamp_int(head, _DEFAULT_HEAD, 1, _HARD_HEAD)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    max_scan_rows = _clamp_int(max_scan_rows, _DEFAULT_SCAN, 1, _HARD_SCAN)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    filter_mode = filter_mode if filter_mode in ("contains", "equals", "regex") else "contains"

    try:
        abs_path = resolve_fs_path(
            file_path,
            app_config=app_config,
            default="",
            must_exist=True,
            expect="file",
        )
    except Exception as e:
        return path_error_result(e, file_path)

    # Issue #338: deny service-owned files (the live JWT signing-key DB,
    # endpoint config, key material) before opening/decoding any bytes.
    service_error = _service_path_error(abs_path)
    if service_error:
        return {
            "success": False,
            "error": service_error,
            "path": abs_path,
            "past_action_summary": f"csv_table denied: {service_error}",
        }

    try:
        with open(abs_path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
            sample = f.read(4096)
            f.seek(0)
            delim = (delimiter or "").strip()[:1] or _sniff_delimiter(sample)
            reader = csv.reader(f, delimiter=delim)

            columns: list[str] = []
            if has_header:
                try:
                    columns = [_clean_cell(c) for c in next(reader)]
                except StopIteration:
                    return {
                        "success": True,
                        "path": abs_path,
                        "columns": [],
                        "rows": [],
                        "row_count": 0,
                        "matched_count": 0,
                        "returned_count": 0,
                        "delimiter": delim,
                        "truncated": False,
                        "past_action_summary": f"CSV {os.path.basename(abs_path)} is empty",
                    }

            col_idx = _column_index(columns, filter_column) if filter_column else None
            filter_active = bool(filter_column and filter_value)
            if filter_column and filter_value and col_idx is None:
                return {
                    "success": False,
                    "error": f"filterColumn {filter_column!r} not found in columns {columns}",
                    "path": abs_path,
                    "columns": columns,
                }
            regex_pattern = None
            if filter_active and filter_mode == "regex":
                if len(filter_value) > _REGEX_PATTERN_CAP:
                    return {
                        "success": False,
                        "error": f"Regex filter too long (max {_REGEX_PATTERN_CAP} chars)",
                        "path": abs_path,
                    }
                if _catastrophic_regex(filter_value):
                    return {
                        "success": False,
                        "error": "Regex filter rejected: nested quantifier/alternation (ReDoS risk)",
                        "path": abs_path,
                    }
                try:
                    regex_pattern = re.compile(filter_value)
                except re.error as e:
                    return {"success": False, "error": f"Invalid regex: {e}", "path": abs_path}

            deadline = time.monotonic() + timeout_seconds
            rows: list[list[str]] = []
            row_count = 0
            matched_count = 0
            total_chars = sum(len(c) for c in columns)
            truncated = False
            timeout_exceeded = False

            for raw_row in reader:
                if row_count >= max_scan_rows:
                    truncated = True
                    break
                # Check every row (not just every 512th) so a slow filter
                # cell cannot stall the turn past the soft deadline.
                if time.monotonic() > deadline:
                    timeout_exceeded = True
                    truncated = True
                    break
                row_count += 1
                row = [_clean_cell(c) for c in raw_row]
                if not any(row):
                    continue

                if filter_active:
                    cell = row[col_idx] if col_idx is not None and col_idx < len(row) else ""
                    if not _matches(cell, filter_value, filter_mode, regex_pattern, deadline):
                        continue
                    matched_count += 1

                if len(rows) < head:
                    added = sum(len(c) for c in row)
                    if total_chars + added > max_chars:
                        truncated = True
                    else:
                        total_chars += added
                        rows.append(row)
                else:
                    truncated = True
    except _RegexTimeout:
        # #208: the hard per-search deadline is reported exactly like the
        # existing cooperative row deadline (observable, not a crash).
        timeout_exceeded = True
        truncated = True
    except Exception as e:
        return {"success": False, "error": f"Could not read CSV: {e}", "path": abs_path}

    result: dict = {
        "success": True,
        "path": abs_path,
        "columns": columns,
        "rows": rows,
        "row_count": row_count,
        "matched_count": matched_count if filter_active else row_count,
        "returned_count": len(rows),
        "delimiter": delim,
        "truncated": truncated,
    }
    if timeout_exceeded:
        result["timeout_exceeded"] = True

    name = os.path.basename(abs_path)
    if filter_active:
        summary = f"Filtered {name} on {filter_column}={filter_value!r} -> {len(rows)}/{matched_count} rows"
    else:
        summary = f"Previewed {name} -> {len(rows)}/{row_count} rows"
    result["past_action_summary"] = summary + (" (truncated)" if truncated else "")
    return result


def generate_csv_table_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    agent = params.get("agent_id") or ""
    requested = params.get("filePath", "")
    request_lines = []
    if agent:
        request_lines.append(f"  Agent: {agent}")
    if requested:
        request_lines.append(f"  Requested file: {requested}")
    request_lines.append(f"  Head: {params.get('head', _DEFAULT_HEAD)}")
    if params.get("filterColumn"):
        request_lines.append(
            f"  Filter: {params.get('filterColumn')} {params.get('filterMode', 'contains')} "
            f"{params.get('filterValue', '')!r}"
        )

    def success_lines(res: dict):
        cols = res.get("columns", [])
        rows = res.get("rows", [])
        lines = [
            f"  File: {res.get('path', requested)}",
            f"  Delimiter: {res.get('delimiter', ',')!r}",
            f"  Columns: {', '.join(str(c) for c in cols) if cols else '(none — first row treated as data)'}",
            f"  Rows: returned {res.get('returned_count', len(rows))} of "
            f"{res.get('matched_count', 0)} matched / {res.get('row_count', 0)} scanned"
            + ("  (truncated)" if res.get("truncated") else ""),
        ]
        if res.get("timeout_exceeded"):
            lines.append("  Note: soft timeout reached while scanning rows")
        lines.append("")
        if cols:
            lines.append("  | " + " | ".join(str(c)[:24] for c in cols))
        for row in rows[:_PREVIEW_ROWS]:
            lines.append("  | " + " | ".join(str(c)[:24] for c in row))
        if len(rows) > _PREVIEW_ROWS:
            lines.append(f"  ... {len(rows) - _PREVIEW_ROWS} more rows in execute result — raise head or narrow filter")
        if not rows:
            lines.append("  (no rows)")
        return lines

    text = build_interface(
        "csv_table",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"filePath": "/path/to/file.csv"}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated output" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class CsvTableHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        return generate_csv_table_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        result = execute_csv_table(
            params.get("filePath", ""),
            head=params.get("head", _DEFAULT_HEAD),
            filter_column=params.get("filterColumn", "") or "",
            filter_value=params.get("filterValue", "") or "",
            filter_mode=params.get("filterMode", "contains"),
            delimiter=params.get("delimiter", "") or "",
            has_header=bool(params.get("hasHeader", True)),
            max_chars=params.get("maxChars", _DEFAULT_MAX_CHARS),
            max_scan_rows=params.get("maxScanRows", _DEFAULT_SCAN),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=params.get("agent_id"),
            app_config=params.get("_app_config"),
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [
                {
                    "app_id": "csv_table",
                    "tab_label": tab_label,
                    "params": {"result": stored},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "Previewed CSV"
        return f"csv_table failed: {result.get('error', 'unknown error')}"
