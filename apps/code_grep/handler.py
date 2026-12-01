from __future__ import annotations

import fnmatch
import os
import re
import signal
import threading
import time
from typing import Optional

from apps._lib.interface import build_interface, tab_result, action_summary
from apps._lib.output import truncate_lines, truncate_text, mark_truncated, preview_lines
from apps._lib.path_guard import (PathAccessError, path_error_result, resolve_fs_path,
                                  service_path_error)
from core.app.app_manager import AppHandler
from apps._lib.results import failure_result

_APP_ID = "code_grep"
_MAX_QUERY_CHARS = 500
_MAX_FILE_BYTES = 512 * 1024
_MAX_TOTAL_BYTES = 8 * 1024 * 1024
_MAX_LINE_CHARS = 200
_MAX_FILES = 300
_MAX_MATCHES = 200
_MAX_CONTEXT_LINES = 3
_INTERFACE_MAX_LINES = 40
_INTERFACE_MAX_CHARS = 4_000
_BINARY_SNIFF_BYTES = 8192
# Bounded-regex guards (issue #109): cap the text handed to the regex engine,
# enforce a wall-clock budget over the scan, and reject the classic
# catastrophic-backtracking shape (a quantified group that itself quantifies
# or alternates) before it ever reaches `re`.
_REGEX_INPUT_CAP = 4096
_REGEX_TIME_BUDGET_SECONDS = 2.0
# #208: local stand-ins for the gate-owned `regex_guard` helper (see
# proposals/_lib-requests.md). The static vetting below now follows nested
# groups, and the search itself gets a real wall-clock deadline via SIGALRM;
# the former `_CATASTROPHIC_RE` could not see through an inner `(` and the old
# deadline was checked outside the one C-level `re.search` call.
_GROUP_QUANTS = ("+", "*", "{")


def _catastrophic_regex(pattern: str) -> bool:
    """Reject a group carrying a quantifier when its body also quantifies.

    Walks the pattern with a per-group stack (skipping escapes and character
    classes), catching `((a+))+`, `(((a+)))+`, `(a+(b+))+` as well as the old
    `(a+)+` / `(a|a)*` shapes, while still allowing `(a)+` and plain `a+`.
    """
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
    """`re.search` with a real wall-clock deadline (main thread only).

    A one-shot SIGALRM interrupts the C regex engine itself, so a single
    catastrophic search cannot stall the turn; handler and timer are restored
    in `finally`. Off the main thread the cooperative deadline check and the
    bounded input remain the mitigation.
    """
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


# #221: local stand-in for gate-owned apps/_lib/scan.py::collect_source_paths.
# Canonical set + this app's __pypackages__ extra; gate owns the shared copy
# (see proposals/_lib-requests.md) and must keep that extra via an argument.
_DEFAULT_EXCLUDE_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    ".pytest_cache", "__pypackages__", ".mypy_cache", ".tox", "dist", "build",
}


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _coerce_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off", ""):
            return False
    return default


# #166: local stand-in for apps/_lib/params.py::split_list(as_set=True)
# (gate owns _lib/). All four live copies share this one core; thin wrappers
# preserve each call site's return type (set here, list in api_diff/
# test_coverage_map). See proposals/_lib-requests.md for the request.
def _split_names_core(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = [p.strip() for p in value.replace("\n", ",").split(",")]
    elif isinstance(value, (list, tuple, set)):
        parts = [str(p).strip() for p in value]
    else:
        parts = [str(value).strip()]
    return [p for p in parts if p]


def _split_names(value) -> set[str]:
    return set(_split_names_core(value))


def _app_config_from(params: dict, handler: Optional[AppHandler] = None) -> dict:
    cfg = params.get("_app_config")
    if isinstance(cfg, dict):
        return cfg
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


def _within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except Exception:
        return False


def _fail(error: str) -> dict:
    return failure_result("code_grep", error,
                          defaults={"matches": [], "match_count": 0, "files_scanned": 0},
                          summary=f"code_grep failed: {error}")


def _match_text(lines: list[str], idx: int, context: int) -> str:
    from apps._lib.snippet import context_window
    excerpt, _ = context_window("\n".join(lines), idx, mode="lines",
                                before=max(0, context), after=max(0, context),
                                max_chars=_MAX_LINE_CHARS,
                                focus_prefix=">" if context > 0 else None,
                                trunc_marker=" ...[t]")
    return excerpt


def execute_code_grep(
    query: str = "",
    regex: bool = False,
    case_sensitive: bool = False,
    path: str = "",
    file_glob: str = "",
    max_files: int = 100,
    max_matches: int = 60,
    context_lines: int = 0,
    app_config: Optional[dict] = None,
) -> dict:
    cfg = app_config if isinstance(app_config, dict) else {}
    query = (query or "").strip()
    if not query:
        return _fail("query is required")
    if len(query) > _MAX_QUERY_CHARS:
        return _fail(f"query is too long (cap {_MAX_QUERY_CHARS} chars)")

    regex = _coerce_bool(regex, False)
    case_sensitive = _coerce_bool(case_sensitive, False)
    file_glob = str(file_glob).strip() if file_glob else ""
    file_cap = _coerce_int(max_files, 100, 1, _MAX_FILES)
    match_cap = _coerce_int(max_matches, 60, 1, _MAX_MATCHES)
    context = _coerce_int(context_lines, 0, 0, _MAX_CONTEXT_LINES)

    flags = 0 if case_sensitive else re.IGNORECASE
    if regex and _catastrophic_regex(query):
        return _fail("regex rejected: nested quantifier/alternation (ReDoS risk)")
    try:
        pattern = re.compile(query if regex else re.escape(query), flags)
    except re.error as e:
        return _fail(f"bad regex: {e}")

    base = str(cfg.get("working_dir") or ".").strip() or "."
    raw = str(path).strip() if path else base
    candidate = raw if os.path.isabs(raw) else os.path.join(base, raw)
    try:
        root = resolve_fs_path(
            candidate, app_config=cfg, default=base,
            must_exist=True, expect="dir",
        )
        # Issues #182/#510: deny service-owned roots before walking.
        _denied = service_path_error(root)
        if _denied:
            return path_error_result(PathAccessError(_denied), raw)
    except Exception as e:
        return path_error_result(e, raw)

    deadline = time.monotonic() + _REGEX_TIME_BUDGET_SECONDS

    excluded = set(_DEFAULT_EXCLUDE_DIRS)
    excluded |= _split_names(cfg.get("exclude_dirs"))

    matches: list[dict] = []
    match_count = 0
    files_scanned = 0
    total_bytes = 0
    truncated = False
    stop = False

    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        if stop:
            break
        dirnames[:] = sorted((d for d in dirnames if d not in excluded), key=str.lower)
        for name in sorted(filenames, key=str.lower):
            if stop:
                break
            if file_glob and not fnmatch.fnmatchcase(name, file_glob):
                continue
            if files_scanned >= file_cap:
                truncated = True
                stop = True
                break

            fp = os.path.join(dirpath, name)
            if not _within(os.path.realpath(fp), root):
                continue  # symlink escaping the guarded tree
            if service_path_error(os.path.realpath(fp)):
                continue  # Issues #182/#510: service-owned content

            files_scanned += 1
            try:
                if os.path.getsize(fp) > _MAX_FILE_BYTES:
                    truncated = True
                    continue
                with open(fp, "rb") as fh:
                    data = fh.read(_MAX_FILE_BYTES + 1)
            except OSError:
                continue
            if len(data) > _MAX_FILE_BYTES:
                truncated = True
                continue
            if b"\0" in data[:_BINARY_SNIFF_BYTES]:
                continue  # binary, skip
            if total_bytes + len(data) > _MAX_TOTAL_BYTES:
                truncated = True
                stop = True
                break
            total_bytes += len(data)

            text = data.decode("utf-8", errors="replace")
            lines = text.splitlines()
            relpath = os.path.relpath(fp, root)
            for idx, line in enumerate(lines):
                if time.monotonic() > deadline:
                    return _fail("regex timeout")
                # Cap the text given to the engine so a pathological line
                # cannot backtrack over the whole (up to 512 KB) file line,
                # and enforce the deadline *inside* the search (#208).
                try:
                    matched = _regex_search(
                        pattern, line[:_REGEX_INPUT_CAP], 0, deadline
                    )
                except _RegexTimeout:
                    return _fail("regex timeout")
                if not matched:
                    continue
                match_count += 1
                if len(matches) < match_cap:
                    matches.append({
                        "path": relpath,
                        "line": idx + 1,
                        "text": _match_text(lines, idx, context),
                    })
                else:
                    truncated = True
                    stop = True
                    break
            if stop:
                break

    result = {
        "success": True,
        "query": query,
        "regex": regex,
        "case_sensitive": case_sensitive,
        "search_root": root,
        "file_glob": file_glob,
        "matches": matches,
        "match_count": match_count,
        "files_scanned": files_scanned,
        "truncated": truncated,
    }
    result["past_action_summary"] = mark_truncated(
        f"code_grep: '{query}' -> {match_count} matches in {files_scanned} files",
        truncated
    )
    return result


def generate_code_grep_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = tab_result(params)

    query = params.get("query") or (result or {}).get("query", "")
    root = params.get("path") or (result or {}).get("search_root", "")
    request_lines: list[str] = []
    if query:
        flags = []
        if (params.get("regex") if params.get("regex") is not None else (result or {}).get("regex")):
            flags.append("regex")
        if (params.get("case_sensitive") if params.get("case_sensitive") is not None else (result or {}).get("case_sensitive")):
            flags.append("case-sensitive")
        request_lines.append(f"  Query: {query}" + (f" ({', '.join(flags)})" if flags else ""))
    if root:
        request_lines.append(f"  Root: {root}")
    if params.get("file_glob") or (result or {}).get("file_glob"):
        request_lines.append(f"  Glob: {params.get('file_glob') or (result or {}).get('file_glob')}")

    def success_lines(res: dict):
        lines = [
            f"  Matches: {res.get('match_count', 0)} in {res.get('files_scanned', 0)} files"
        ]
        if res.get("truncated"):
            lines.append("  (capped: files/matches/bytes)")
        all_rows = [
            f"{m.get('path', '')}:{m.get('line', '')}: {str(m.get('text', '')).replace(chr(10), ' / ')}"
            for m in res.get("matches", [])
        ]
        lines.append("")
        if not all_rows:
            lines.append("  (no matches)")
            return lines
        preview, pre_trunc, _, _ = truncate_lines(
            "\n".join(all_rows[:8]),
            max_lines=8,
            max_chars=_INTERFACE_MAX_CHARS,
        )
        lines.extend("  " + line for line in preview.splitlines())
        if len(all_rows) > 8 or pre_trunc:
            lines.append(f"  ... ({len(all_rows) - 8 if len(all_rows) > 8 else 0} more matches in execute result — raise max_matches or narrow file_glob)")
        return lines

    return build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"query": "TODO"}.',
    )


class CodeGrepHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_code_grep_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        app_config = _app_config_from(params, self)
        result = execute_code_grep(
            query=params.get("query", ""),
            regex=params.get("regex", False),
            case_sensitive=params.get("case_sensitive", False),
            path=params.get("path", ""),
            file_glob=params.get("file_glob", ""),
            max_files=params.get("max_files", 100),
            max_matches=params.get("max_matches", 60),
            context_lines=params.get("context_lines", 0),
            app_config=app_config,
        )

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            stored["query"] = result.get("query", params.get("query", ""))
            result["_update_tabs"] = [
                {
                    "app_id": _APP_ID,
                    "tab_label": tab_label,
                    "params": {"result": stored, "agent_id": params.get("agent_id", "")},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return action_summary(result, "code_grep", (
            f"code_grep: {result.get('query', '')} -> {result.get('match_count', 0)} matches"
            + (" (truncated)" if result.get("truncated") else "")
        ))
