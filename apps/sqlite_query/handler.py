from __future__ import annotations

import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler
from apps._lib.interface import tab_result


# Issue #182: the default jail root (process CWD) contains the live service
# state, so resolve_fs_path alone happily resolves `data/cognithor.db`. Gate
# owns apps/_lib/path_guard.py, so keep a local stand-in here and in
# read_from_file until the shared, non-overridable deny-list lands there.
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DENIED_DIRS = ("data", ".git")
_DENIED_FILE_NAMES = frozenset({
    "endpoint_config.json", "cognithor.db", "cognithor_logs.db",
    ".env", ".git-credentials", ".netrc", "id_rsa", "id_ed25519",
})
_DENIED_SUFFIXES = (".pem", ".key", ".p12", ".pfx")


def _service_path_error(resolved: str) -> Optional[str]:
    """Return an observable policy error for service-owned paths (issue #182).

    Checked AFTER resolve_fs_path (so symlinks are already followed) but
    independent of app_config, so no fs_allow_roots/allowed_roots value can
    override it. Marked for mechanical replacement by gate's shared helper.
    """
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


_CELL_MAX = 200
_TOTAL_TEXT_MAX = 8000

# Issue #059: tab params are persisted and the interface rebuilt every turn,
# so store only what the renderer actually shows.
_PERSIST_ROW_CAP = 20
_PERSIST_QUERY_CHARS = 200


def _compact_result_for_tab_params(result: dict) -> dict:
    """Return a persistence-safe copy of a query result (issue #059).

    Keep outcome metadata and a preview matching the interface render budget;
    record what was dropped so the human reading the rebuilt tab can see that
    stored state is compacted rather than assuming the rows are gone.
    """
    stored = {k: v for k, v in result.items() if not k.startswith("_")}
    rows = stored.get("rows")
    if isinstance(rows, list) and len(rows) > _PERSIST_ROW_CAP:
        stored["rows"] = rows[:_PERSIST_ROW_CAP]
        stored["rows_omitted"] = len(rows) - _PERSIST_ROW_CAP
        stored["params_compacted"] = True
    query = stored.get("query")
    if isinstance(query, str) and len(query) > _PERSIST_QUERY_CHARS:
        stored["query"] = query[:_PERSIST_QUERY_CHARS] + f"... ({len(query) - _PERSIST_QUERY_CHARS} more chars)"
        stored["query_persist_truncated"] = True
        stored["params_compacted"] = True
    return stored

# Issue #095: sqlite3.connect(timeout=...) is only the lock-acquisition wait,
# not a statement-execution deadline. Bound execution with a VM progress
# handler so a pathological plan aborts instead of hanging the agent turn.
_DEFAULT_TIMEOUT_SECONDS = 2.0
_MIN_TIMEOUT_SECONDS = 1.0
_MAX_TIMEOUT_SECONDS = 15.0
_MAX_QUERY_CHARS = 8000
_PROGRESS_OPS = 1000


def _clamp_timeout_seconds(value) -> float:
    try:
        seconds = float(value) if value not in (None, "") else _DEFAULT_TIMEOUT_SECONDS
    except (TypeError, ValueError):
        seconds = _DEFAULT_TIMEOUT_SECONDS
    return min(_MAX_TIMEOUT_SECONDS, max(_MIN_TIMEOUT_SECONDS, seconds))


def _as_bool(value, default: bool = False) -> bool:
    """Canonical local stand-in for apps._lib.params.as_bool (issue #181).

    Gate owns ``apps/_lib/``; delete this copy when the shared helper lands.
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if not s:
            return default
        return s in ("1", "true", "yes", "y", "on")
    return bool(value)


def _write_mode(params: dict, app_config: Optional[dict] = None) -> str:
    """Resolve query mode: "read-only", "needs-confirm", or "write".

    Issue #057: writes are off by default. A read-write connection requires an
    explicit ``allow_write`` opt-in (per-call param or per-agent config) AND a
    per-call ``confirm_write`` acknowledgement, so an accidental or injected
    SQL string cannot silently mutate a database.
    """
    cfg = app_config if isinstance(app_config, dict) else {}
    raw_allow = params.get("allow_write")
    if raw_allow in (None, ""):
        raw_allow = cfg.get("allow_write", False)
    if not _as_bool(raw_allow):
        return "read-only"
    if not _as_bool(params.get("confirm_write", False)):
        return "needs-confirm"
    return "write"


# Issue #186: `dbPath` confinement (resolve_fs_path) only guards the *main*
# database file. SQLite statements that open/create a different file —
# ATTACH, DETACH and VACUUM INTO — never pass through that guard. SQLite's
# `mode=ro` URI protects only the main handle, so this must be enforced for
# both modes. Deny at the statement level (before execution) and back it up
# with a connection authorizer so no execution path can smuggle one through.
_LEADING_VERB_RE = re.compile(r"^\s*([A-Za-z]+)")
_FILE_SIDE_EFFECT_VERBS = {"ATTACH", "DETACH", "VACUUM"}
_READONLY_VERBS = {"SELECT", "WITH", "VALUES", "PRAGMA", "EXPLAIN"}
_DENIED_AUTHORIZER_ACTIONS = {
    sqlite3.SQLITE_ATTACH,
    sqlite3.SQLITE_DETACH,
    getattr(sqlite3, "SQLITE_LOAD_EXTENSION", -1),
}


def _leading_verb(query: str) -> str:
    """Return the first SQL verb, ignoring leading whitespace and comments."""
    s = query.strip()
    while True:
        if s.startswith("--"):
            newline = s.find("\n")
            if newline < 0:
                return ""
            s = s[newline + 1:].strip()
            continue
        if s.startswith("/*"):
            end = s.find("*/")
            if end < 0:
                return ""
            s = s[end + 2:].strip()
            continue
        break
    match = _LEADING_VERB_RE.match(s)
    return match.group(1).upper() if match else ""


def _statement_policy_error(query: str, mode: str) -> Optional[str]:
    """Return a policy error string when a statement must be refused up front.

    Called before `cur.execute`, so a refused statement never gets the chance
    to create a file or mutate the database. Returns None when the statement
    is allowed to proceed to SQLite.
    """
    verb = _leading_verb(query)
    if verb in _FILE_SIDE_EFFECT_VERBS:
        return (
            f"Blocked: {verb} statements can create or replace database files "
            "outside the allowed roots (dbPath confinement covers only the main DB)."
        )
    if mode != "write":
        if verb not in _READONLY_VERBS:
            return (
                f"Read-only mode blocks {verb or 'this'} statement; writes require "
                "allow_write=true and confirm_write=true."
            )
        if verb == "PRAGMA" and "=" in query:
            return (
                "Read-only mode blocks PRAGMA assignments; writes require "
                "allow_write=true and confirm_write=true."
            )
    return None


def _deny_file_side_effects(action, arg1, arg2, db_name, source) -> int:
    """Connection authorizer: refuse ATTACH/DETACH/extension loads for both modes."""
    if action in _DENIED_AUTHORIZER_ACTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _mode_label(params: dict, result: Optional[dict]) -> str:
    if result and result.get("query_mode"):
        return "write" if result["query_mode"] == "write" else "read-only"
    if _as_bool(params.get("allow_write")) and _as_bool(params.get("confirm_write")):
        return "write"
    return "read-only"


def _truncate_cell(value: Any) -> Any:
    if isinstance(value, str) and len(value) > _CELL_MAX:
        return value[:_CELL_MAX] + f"... ({len(value) - _CELL_MAX} more chars)"
    if isinstance(value, (bytes, bytearray)):
        return f"<blob {len(value)} bytes>"
    return value


def execute_sqlite_query(
    db_path: str,
    query: str,
    query_params: Optional[list | tuple] = None,
    max_rows: int = 50,
    timeout_seconds=None,
    app_config: Optional[dict] = None,
    allow_write=None,
    confirm_write=None,
) -> dict:
    mode = _write_mode(
        {"allow_write": allow_write, "confirm_write": confirm_write},
        app_config,
    )
    mode_label = "write" if mode == "write" else "read-only"
    query = (query or "").strip()
    if not db_path:
        return {"success": False, "error": "dbPath is required"}
    if not query:
        return {"success": False, "error": "query is required"}
    if len(query) > _MAX_QUERY_CHARS:
        return {
            "success": False,
            "error": f"query too long ({len(query)} chars, max {_MAX_QUERY_CHARS})",
        }

    timeout_seconds = _clamp_timeout_seconds(timeout_seconds)

    try:
        max_rows = int(max_rows)
    except (TypeError, ValueError):
        max_rows = 50
    if max_rows < 1:
        max_rows = 1
    if max_rows > 500:
        max_rows = 500

    if query_params is None:
        query_params = []
    if not isinstance(query_params, (list, tuple)):
        return {"success": False, "error": "queryParams must be a list"}

    # Fail closed before touching the database: allow_write alone is not a
    # licence to write; the caller must also explicitly confirm each write.
    if mode == "needs-confirm":
        return {
            "success": False,
            "error": (
                "Write mode requires allow_write=true AND confirm_write=true; "
                "no statement was executed (query mode: read-only)."
            ),
            "query_mode": "read-only",
            "dbPath": db_path,
            "query": query,
        }

    # Issue #031: confine dbPath to the same allowed roots the filesystem apps
    # use, so the app cannot open arbitrary SQLite databases on the host.
    # The shared guard resolves symlinks and rejects escapes; per-agent config
    # may extend the default roots via fs_allow_roots / allowed_roots.
    try:
        db_abs = resolve_fs_path(
            db_path,
            app_config=app_config,
            default="",
            must_exist=True,
            expect="file",
        )
    except Exception as e:
        err = path_error_result(e, db_path)
        err.update({
            "query_mode": mode_label,
            "dbPath": db_path,
            "query": query,
            "past_action_summary": f"sqlite_query denied: {err.get('error', str(e))}",
        })
        return err

    # Issue #182: a path inside the jail can still be the live service DB.
    service_error = _service_path_error(db_abs)
    if service_error:
        return {
            "success": False,
            "error": service_error,
            "query_mode": mode_label,
            "dbPath": db_abs,
            "query": query,
            "elapsed_ms": 0,
            "past_action_summary": f"sqlite_query denied: {service_error}",
        }

    # Issue #186: refuse file-creating / non-read statements BEFORE SQLite
    # runs them. resolve_fs_path confines only `dbPath`; ATTACH/DETACH/VACUUM
    # INTO open a second, unguarded file and mode=ro does not stop them.
    policy_error = _statement_policy_error(query, mode)
    if policy_error:
        return {
            "success": False,
            "error": policy_error,
            "query_mode": mode_label,
            "dbPath": db_abs,
            "query": query,
            "elapsed_ms": 0,
            "past_action_summary": f"sqlite_query denied: {policy_error}",
        }

    conn = None
    start = time.perf_counter()
    state = {"timed_out": False}

    def _progress() -> int:
        if time.perf_counter() - start > timeout_seconds:
            state["timed_out"] = True
            return 1
        return 0

    def _elapsed_ms() -> int:
        return int((time.perf_counter() - start) * 1000)

    try:
        if mode == "write":
            conn = sqlite3.connect(db_abs, timeout=5.0)
        else:
            # Issue #057: read-only is the default. SQLite's mode=ro URI is
            # authoritative — no SQL trick can turn this handle into a write
            # connection, so DML/DDL fails inside SQLite itself.
            conn = sqlite3.connect(
                Path(db_abs).as_uri() + "?mode=ro", timeout=5.0, uri=True
            )
        conn.row_factory = sqlite3.Row
        # Issue #186: defense in depth for both modes. Even if a statement
        # slips past the classifier above, the connection refuses to open a
        # second database file or load an extension.
        conn.set_authorizer(_deny_file_side_effects)
        if mode != "write":
            conn.execute("PRAGMA query_only=ON")
        conn.set_progress_handler(_progress, _PROGRESS_OPS)
        cur = conn.cursor()
        cur.execute(query, tuple(query_params))

        result: dict[str, Any] = {
            "success": True,
            "query_mode": mode_label,
            "dbPath": db_abs,
            "query": query,
        }

        if cur.description:
            columns = [col[0] for col in cur.description]
            rows_raw = cur.fetchmany(max_rows + 1)
            truncated = len(rows_raw) > max_rows
            rows_raw = rows_raw[:max_rows]
            rows = []
            total_chars = 0
            for row in rows_raw:
                items = []
                for v in row:
                    tv = _truncate_cell(v)
                    total_chars += len(str(tv))
                    items.append(tv)
                rows.append(items)
                if total_chars > _TOTAL_TEXT_MAX:
                    truncated = True
                    break
            result.update({
                "columns": columns,
                "rows": rows,
                "row_count": len(rows),
                "truncated": truncated,
                "elapsed_ms": _elapsed_ms(),
            })
        else:
            if mode != "write":
                # A statement with no result set is not a read. Never commit
                # in read-only mode; surface an explicit, observable refusal.
                return {
                    "success": False,
                    "error": (
                        "Read-only mode: statement produced no result set. "
                        "Writes require allow_write=true and confirm_write=true."
                    ),
                    "query_mode": "read-only",
                    "dbPath": db_abs,
                    "query": query,
                    "elapsed_ms": _elapsed_ms(),
                }
            conn.commit()
            result.update({
                "columns": [],
                "rows": [],
                "row_count": 0,
                "changes": cur.rowcount if cur.rowcount is not None else 0,
                "last_row_id": cur.lastrowid,
                "elapsed_ms": _elapsed_ms(),
            })

        return result
    except sqlite3.Error as e:
        if state["timed_out"] or "interrupted" in str(e).lower():
            return {
                "success": False,
                "error": f"query timed out after {int(timeout_seconds * 1000)}ms; pass timeout_seconds=<1-15> to extend",
                "query_mode": mode_label,
                "dbPath": db_abs,
                "query": query,
                "elapsed_ms": _elapsed_ms(),
                "past_action_summary": f"sqlite_query timed out after {int(timeout_seconds * 1000)}ms",
            }
        msg = str(e)
        if "not authorized" in msg.lower():
            msg = (
                "Blocked by SQL policy: this statement would open or modify a "
                "database file outside the allowed roots: " + msg
            )
        elif mode != "write" and "readonly" in msg.lower():
            msg = (
                "Read-only mode blocked this statement (writes require "
                "allow_write=true and confirm_write=true): " + msg
            )
        return {
            "success": False,
            "error": f"SQLite error: {msg}",
            "query_mode": mode_label,
            "dbPath": db_abs,
            "query": query,
            "elapsed_ms": _elapsed_ms(),
        }
    except Exception as e:
        return {"success": False, "error": str(e), "query_mode": mode_label,
                "dbPath": db_abs, "query": query, "elapsed_ms": _elapsed_ms()}
    finally:
        if conn is not None:
            try:
                conn.set_progress_handler(None, 0)
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass


def generate_sqlite_query_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    # Imported once at the top: the render paths below are nested scopes, so a
    # conditional import would leave `_truncate_text` unbound (NameError) when
    # the tab params carry a result but no dbPath (issue: run-killing 500).
    from apps._lib.output import truncate_text as _truncate_text
    label = f" ({tab_label})" if tab_label else ""
    lines = [
        f"[sqlite_query]{label}",
    ]

    if result is None:
        result = tab_result(params)

    mode = _mode_label(params, result)
    if mode == "write":
        lines.append("  Query mode: write (explicit allow_write + confirm_write)")
    else:
        lines.append("  Query mode: read-only (writes need allow_write + confirm_write)")
    lines.append("")

    db_path = params.get("dbPath", "")
    query = params.get("query", "")
    if db_path:
        # Issue #473: cap the display; execute keeps the full dbPath.
        lines.append(f"  Database: {_truncate_text(os.path.abspath(os.path.expanduser(db_path)), max_chars=200, marker='...')[0]}")
    if query:
        q_preview = query if len(query) <= 200 else query[:200] + "..."
        lines.append(f"  Query: {q_preview}")

    if result and result.get("success"):
        if result.get("elapsed_ms") is not None:
            lines.append(f"  Query time: {result.get('elapsed_ms')} ms")
        if result.get("columns"):
            cols = result.get("columns", [])
            rows = result.get("rows", [])
            # Issue #508: cap every alias — a 4k-char alias must not evict the tab.
            lines.append(f"  Columns: {', '.join(_truncate_text(str(c), max_chars=120, marker='...')[0] for c in cols)}")
            lines.append(f"  Rows: {result.get('row_count', len(rows))}"
                         + (" (truncated)" if result.get("truncated") else ""))
            lines.append("")
            for row in rows[:20]:
                pairs = []
                for i, col in enumerate(cols):
                    val = row[i] if i < len(row) else None
                    # Issue #508: cap alias and cell; the repr-style format stays.
                    pairs.append(f"{_truncate_text(str(col), max_chars=120, marker='...')[0]}={_truncate_text(repr(val), max_chars=200, marker='...')[0]}")
                lines.append("  - " + ", ".join(pairs))
            # Issue #059: rows beyond the render budget are dropped from
            # persisted params; `rows_omitted` keeps the count observable.
            try:
                omitted = int(result.get("rows_omitted") or 0)
            except (TypeError, ValueError):
                omitted = 0
            omitted += max(0, len(rows) - 20)
            if omitted:
                lines.append(f"  ... and {omitted} more rows")
            if result.get("params_compacted"):
                lines.append("  (stored result compacted for tab params; re-run execute for full detail)")
        else:
            lines.append(f"  Changes: {result.get('changes', 0)}")
            if result.get("last_row_id") is not None:
                lines.append(f"  Last row id: {result.get('last_row_id')}")
            lines.append("  (no result set)")
    elif result:
        lines.append(f"  Error: {_truncate_text(str(result.get('error', 'Unknown error')), max_chars=300, marker='...')[0]}")
    else:
        lines.append(
            "  Not executed yet. Read-only by default: "
            'execute with {"dbPath": "...", "query": "..."}. '
            "Writes need allow_write=true + confirm_write=true."
        )

    # Issue #508: final backstop so no input class can exceed the budget.
    text = "\n".join(lines)
    from apps._lib.output import truncate_lines as _truncate_lines
    out, _, _, _ = _truncate_lines(text, max_lines=50, max_chars=8000)
    return out


class SqliteQueryHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        return generate_sqlite_query_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        result = execute_sqlite_query(
            params.get("dbPath", ""),
            params.get("query", ""),
            query_params=params.get("queryParams"),
            max_rows=params.get("max_rows", 50),
            timeout_seconds=params.get("timeout_seconds"),
            app_config=params.get("_app_config"),
            allow_write=params.get("allow_write"),
            confirm_write=params.get("confirm_write"),
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = _compact_result_for_tab_params(result)
            result["_update_tabs"] = [
                {
                    "app_id": "sqlite_query",
                    "tab_label": tab_label,
                    "params": {"result": stored},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        mode = _mode_label(params, result)
        prefix = "[read-only] " if mode == "read-only" else "[write] "
        if result.get("success"):
            if result.get("columns"):
                return prefix + f"Queried {os.path.basename(result.get('dbPath', '?'))} -> {result.get('row_count', 0)} row(s)"
            return prefix + f"Executed SQL on {os.path.basename(result.get('dbPath', '?'))} -> {result.get('changes', 0)} change(s)"
        return prefix + f"sqlite_query failed: {result.get('error', 'unknown error')}"
