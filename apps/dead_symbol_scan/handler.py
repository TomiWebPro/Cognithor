"""dead_symbol_scan — deterministic, read-only AST dead-symbol detector.

Parses path-guarded working-dir ``.py`` files with ``ast`` (never imports or
executes them), builds a definition table (module functions/classes + methods)
and a whole-tree reference index (loads, attribute names and optional string
mentions), and emits capped ``dead`` rows with a rooted ``kept`` list, an
advisory ``safe_delete`` flag and ready-to-paste ``read_from_file`` /
``change_impact`` params. Results are echoed into this app's own tab via
``_update_tabs`` (tab-authoritative — no process global). Pure stdlib,
read-only: no shell, writes, network or execution of scanned code. Imports
only core.app.app_manager.AppHandler and apps._lib.*.
"""
from __future__ import annotations

import ast
import json
import os
import re
from collections import Counter
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import PathAccessError, path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "dead_symbol_scan"
_DEFAULT_PATHS = '["apps"]'
_DEFAULT_ENTRY_NAMES = "main,execute,generate_interface,setup,teardown"
_EXCLUDE_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    ".pytest_cache", ".mypy_cache", ".tox", "dist", "build",
}
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MAX_FILE_BYTES = 512 * 1024
_MAX_TOTAL_BYTES = 8 * 1024 * 1024
_MAX_FILES_CAP = 500
_MAX_SYMBOLS_CAP = 100
_MAX_CHARS_CAP = 1000
_MAX_KEPT_CAP = 40
_MAX_SKIPPED_CAP = 50
_INTERFACE_LINES = 50
_INTERFACE_CHARS = 4_000
_EMPTY_HINT = 'Not executed yet. Execute with {"paths":"[\\"apps\\"]"}.'
_VALID_OPS = ("scan", "list", "clear")


# --------------------------------------------------------------------------- #
# small coercion / parsing helpers
# --------------------------------------------------------------------------- #
def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean(value, max_chars: int = 260) -> str:
    text = str(value) if value is not None else ""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text).strip()
    out, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return out


def _as_bool(value, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _split_names(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = [p.strip() for p in value.replace("\n", ",").split(",")]
    elif isinstance(value, (list, tuple, set)):
        parts = [str(p).strip() for p in value]
    else:
        parts = [str(value).strip()]
    return [p for p in parts if p]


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


def _parse_paths(raw) -> list[str]:
    """Parse `paths` as a JSON list of strings (or a native list)."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raw = _DEFAULT_PATHS
    parsed = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"paths must be a JSON list of strings: {exc}") from exc
    if not isinstance(parsed, (list, tuple)):
        raise ValueError("paths must be a JSON list of strings")
    out: list[str] = []
    for item in parsed:
        if not isinstance(item, str):
            raise ValueError("paths must be a JSON list of strings")
        if item.strip():
            out.append(item.strip())
    return out


def _parse_obj(raw):
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return dict(parsed) if isinstance(parsed, dict) else None
    return None


def _within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# guarded file discovery + reading
# --------------------------------------------------------------------------- #
def _collect_paths(paths: list[str], base: str, cfg: dict,
                   skipped: list, max_chars: int) -> list[str]:
    """Resolve JSON-list paths to guarded .py files.

    Path-guard denials (absolute/outside/symlink escapes) raise PathAccessError
    and are converted by the caller into a clean success=False error. Missing
    paths and unreadable files become skipped rows.
    """
    files: list[str] = []
    seen: set[str] = set()

    def add(fp: str, root: str) -> None:
        fp = os.path.normpath(fp)
        if not os.path.isfile(fp):
            return
        if not _within(os.path.realpath(fp), os.path.realpath(root)):
            return
        if fp in seen:
            return
        seen.add(fp)
        files.append(fp)

    for raw in paths:
        rp = _clean(raw, max_chars)
        if not rp:
            continue
        candidate = rp if os.path.isabs(rp) else os.path.join(base, rp)
        try:
            resolved = resolve_fs_path(candidate, app_config=cfg,
                                       default=base, must_exist=False)
        except PathAccessError:
            raise
        except Exception as exc:
            skipped.append({"path": rp,
                            "reason": _clean(f"path error: {type(exc).__name__}: {exc}", max_chars)})
            continue
        if os.path.isdir(resolved):
            for dirpath, dirnames, filenames in os.walk(
                    resolved, topdown=True, followlinks=False):
                dirnames[:] = sorted(
                    (d for d in dirnames if d not in _EXCLUDE_DIRS), key=str.lower)
                for name in sorted(filenames, key=str.lower):
                    if name.endswith(".py"):
                        add(os.path.join(dirpath, name), resolved)
        elif os.path.isfile(resolved):
            add(resolved, os.path.dirname(resolved) or base)
        else:
            skipped.append({"path": rp, "reason": _clean("path not found", max_chars)})
    return files


def _read_source(fp: str, byte_cap: int):
    """Return (text or None, truncated, skip_reason)."""
    try:
        if os.path.getsize(fp) > byte_cap:
            return None, True, "oversized file skipped"
        with open(fp, "rb") as fh:
            data = fh.read(byte_cap + 1)
    except OSError as exc:
        return None, False, f"unreadable: {type(exc).__name__}"
    if len(data) > byte_cap:
        return None, True, "oversized file skipped"
    if b"\0" in data[:8192]:
        return None, False, "binary file skipped"
    return data.decode("utf-8", errors="replace"), False, ""


def _display_path(fp: str, base: str) -> str:
    rel = os.path.relpath(fp, base)
    return rel.replace(os.sep, "/") if not rel.startswith("..") else os.path.basename(fp)


# --------------------------------------------------------------------------- #
# AST definition / reference extraction
# --------------------------------------------------------------------------- #
def _decorator_name(node) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Call):
        return _decorator_name(node.func)
    return ""


def _base_names(node) -> set[str]:
    out: set[str] = set()
    for base in getattr(node, "bases", ()):
        if isinstance(base, ast.Name):
            out.add(base.id)
        elif isinstance(base, ast.Attribute):
            out.add(base.attr)
    return out


def _mk_def(rel: str, node, kind: str, qualname: str, max_chars: int,
            is_init: bool, class_name: str = "", handler_hook: bool = False) -> dict:
    name = qualname.rsplit(".", 1)[-1]
    return {
        "file": _clean(rel, max_chars),
        "line": int(getattr(node, "lineno", 0) or 0),
        "kind": kind,
        "simple": name,
        "qual": _clean(qualname, max_chars),
        "is_init": is_init,
        "class_name": class_name,
        "handler_hook": handler_hook,
    }


def _collect_defs(parsed, max_chars: int):
    """Return (defs, all_names, decorator_names)."""
    defs: list[dict] = []
    all_names: set[str] = set()
    decorator_names: set[str] = set()
    for rel, _tree in parsed:
        is_init = os.path.basename(rel) == "__init__.py"
        for node in ast.walk(_tree):
            if isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name) and tgt.id == "__all__":
                        val = node.value
                        if isinstance(val, (ast.List, ast.Tuple, ast.Set)):
                            for elt in val.elts:
                                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                    all_names.add(elt.value)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                for dec in getattr(node, "decorator_list", ()):
                    nm = _decorator_name(dec)
                    if nm:
                        decorator_names.add(nm)
        for node in _tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                defs.append(_mk_def(rel, node, "function", node.name, max_chars, is_init))
            elif isinstance(node, ast.ClassDef):
                defs.append(_mk_def(rel, node, "class", node.name, max_chars, is_init))
                is_handler = "AppHandler" in _base_names(node)
                for m in node.body:
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        defs.append(_mk_def(
                            rel, m, "method", f"{node.name}.{m.name}", max_chars,
                            is_init, class_name=node.name, handler_hook=is_handler))
    return defs, all_names, decorator_names


def _collect_refs(parsed, string_refs: bool):
    name_counts: Counter = Counter()
    attr_counts: Counter = Counter()
    string_counts: Counter = Counter()
    for _rel, tree in parsed:
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                name_counts[node.id] += 1
            elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
                attr_counts[node.attr] += 1
            elif string_refs and isinstance(node, ast.Constant) and isinstance(node.value, str):
                val = node.value
                if val and _IDENT_RE.match(val):
                    string_counts[val] += 1
    return name_counts, attr_counts, string_counts


def _base_root_reason(rec: dict, all_names: set, decorator_names: set,
                      entry_names: set) -> str:
    name = rec["simple"]
    if name.startswith("__") and name.endswith("__"):
        return "dunder"
    if name in entry_names:
        return "entry name"
    if name.startswith("test_"):
        return "test_*"
    if name in decorator_names:
        return "decorator"
    if name in all_names:
        return "__all__"
    if rec["handler_hook"]:
        return "AppHandler hook"
    return ""


# --------------------------------------------------------------------------- #
# core execution
# --------------------------------------------------------------------------- #
def _fail(error: str, op: str = "scan") -> dict:
    return {
        "success": False,
        "op": op,
        "files_scanned": 0, "definitions": 0, "symbol_count": 0,
        "dead": [], "kept": [], "public_count": 0, "safe_delete": False,
        "focus_params": {}, "impact_params": {}, "skipped": [],
        "truncated": False, "error": error,
        "past_action_summary": f"dead_symbol_scan failed: {error}",
    }


def _run_scan(params: dict, cfg: dict, op: str) -> dict:
    max_files = _coerce_int(
        params.get("max_files", cfg.get("max_files", 200)), 200, 1, _MAX_FILES_CAP)
    max_symbols = _coerce_int(
        params.get("max_symbols", cfg.get("max_symbols", 40)), 40, 1, _MAX_SYMBOLS_CAP)
    max_chars = _coerce_int(
        params.get("max_chars", cfg.get("max_chars", 260)), 260, 1, _MAX_CHARS_CAP)
    entry_names = set(_split_names(
        params.get("entry_names", cfg.get("entry_names", _DEFAULT_ENTRY_NAMES))))
    string_refs = _as_bool(
        params.get("string_refs", cfg.get("string_refs", True)), True)
    include_tests = _as_bool(
        params.get("include_tests", cfg.get("include_tests", True)), True)
    base = str(params.get("working_dir") or cfg.get("working_dir") or ".").strip() or "."

    try:
        paths = _parse_paths(params.get("paths", cfg.get("paths", _DEFAULT_PATHS)))
    except ValueError as exc:
        return _fail(str(exc), op)

    skipped: list[dict] = []
    try:
        files = _collect_paths(paths, base, cfg, skipped, max_chars)
    except Exception as exc:  # path-guard denial -> clean failure
        out = path_error_result(exc, "")
        out.update(_fail(out.get("error", str(exc)), op))
        out["success"] = False
        return out

    truncated = False
    if len(files) > max_files:
        truncated = True
    files = files[:max_files]

    parsed: list[tuple[str, object]] = []
    total_bytes = 0
    for fp in files:
        text, file_trunc, reason = _read_source(fp, _MAX_FILE_BYTES)
        truncated = truncated or file_trunc
        if text is None:
            if reason:
                skipped.append({"path": _display_path(fp, base),
                                "reason": _clean(reason, max_chars)})
            continue
        # test files still enter the reference universe unless excluded
        if not include_tests:
            rel_check = _display_path(fp, base).replace("\\", "/")
            if "/tests/" in f"/{rel_check}" or rel_check.startswith("test_") \
                    or "/test_" in f"/{rel_check}":
                continue
        total_bytes += len(text)
        if total_bytes > _MAX_TOTAL_BYTES:
            truncated = True
            break
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            skipped.append({
                "path": _display_path(fp, base),
                "reason": _clean(f"syntax error line {exc.lineno}: {exc.msg}", max_chars),
            })
            continue
        parsed.append((_display_path(fp, base), tree))

    defs, all_names, decorator_names = _collect_defs(parsed, max_chars)
    name_counts, attr_counts, string_counts = _collect_refs(parsed, string_refs)

    # rooting (the safety layer) — name rules first, then rooted-class rule.
    rooted: dict[int, str] = {}
    for rec in defs:
        reason = _base_root_reason(rec, all_names, decorator_names, entry_names)
        if reason:
            rooted[id(rec)] = reason
    rooted_classes = {
        rec["simple"] for rec in defs
        if rec["kind"] == "class" and id(rec) in rooted
    }
    for rec in defs:
        if rec["kind"] == "method" and id(rec) not in rooted \
                and rec["class_name"] in rooted_classes:
            rooted[id(rec)] = "rooted class"

    kept: list[dict] = []
    dead_all: list[dict] = []
    for rec in defs:
        reason = rooted.get(id(rec), "")
        simple = rec["simple"]
        refs = (name_counts[simple] + attr_counts[simple]
                + (string_counts[simple] if string_refs else 0))
        if reason:
            if len(kept) < _MAX_KEPT_CAP:
                kept.append({"name": rec["qual"], "reason": reason})
            else:
                truncated = True
            continue
        if refs != 0:
            continue  # referenced somewhere -> not dead
        public = not simple.startswith("_")
        if public and (simple in all_names or rec["is_init"]):
            risk = "high"
            why = "__init__.py export" if rec["is_init"] else "public export"
        elif public:
            risk = "medium"
            why = "public name"
        else:
            risk = "low"
            why = "private name"
        dead_all.append({
            "file": rec["file"], "line": rec["line"], "kind": rec["kind"],
            "name": _clean(simple, max_chars), "qualname": rec["qual"],
            "refs": refs, "risk": risk, "reason": why,
            "focus_params": {"file": rec["file"], "line": rec["line"]},
        })

    symbol_count = len(dead_all)
    public_count = sum(1 for row in dead_all if row["risk"] == "high")
    safe_delete = public_count == 0 and all(r["refs"] == 0 for r in dead_all)
    dead = dead_all[:max_symbols]
    if symbol_count > len(dead):
        truncated = True
    if len(skipped) > _MAX_SKIPPED_CAP:
        truncated = True
    skipped = skipped[:_MAX_SKIPPED_CAP]

    focus_params = dead[0]["focus_params"] if dead else {}
    impact_params: dict = {}
    if dead:
        top = dead[0]
        impact_params = {"target": top["name"], "path": top["file"], "op": "build"}

    summary = (
        f"dead_symbol_scan: files={len(parsed)} dead={symbol_count} "
        f"public={public_count} safe={'yes' if safe_delete else 'no'}"
        + (" (truncated)" if truncated else "")
    )
    return {
        "success": True,
        "op": op,
        "files_scanned": len(parsed),
        "definitions": len(defs),
        "symbol_count": symbol_count,
        "dead": dead,
        "kept": kept,
        "public_count": public_count,
        "safe_delete": safe_delete,
        "focus_params": focus_params,
        "impact_params": impact_params,
        "skipped": skipped,
        "truncated": truncated,
        "past_action_summary": summary,
    }


# --------------------------------------------------------------------------- #
# own-tab state read-back (tab-authoritative, no process global)
# --------------------------------------------------------------------------- #
def _tab_field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _normalise_tab(rec) -> dict:
    params = {}
    raw_params = _tab_field(rec, "params")
    app_id = _tab_field(rec, "app_id", "")
    tab_label = _tab_field(rec, "tab_label")
    if raw_params:
        if isinstance(raw_params, dict):
            params = raw_params
        else:
            try:
                params = json.loads(raw_params) or {}
            except (ValueError, TypeError):
                params = {}
    if not isinstance(params, dict):
        params = {}
    return {"app_id": app_id or "", "tab_label": tab_label or None, "params": params}


def _live_tabs(ctx, agent_id: str, max_tabs: int = 40) -> list[dict]:
    """Read this agent's open tabs through the injected context (read-only)."""
    if not agent_id:
        return []
    finder = getattr(ctx, "list_open_tabs", None)
    if callable(finder):
        try:
            rows = finder(agent_id, max_tabs=max_tabs)
            if isinstance(rows, list):
                return [_normalise_tab(r) for r in rows]
        except Exception:
            pass
    mgr = getattr(ctx, "_agent_app_mgr", None)
    records = None
    lister = getattr(mgr, "list_open_apps", None)
    if callable(lister):
        try:
            records = lister(agent_id)
        except Exception:
            records = None
    if records is None:
        query = getattr(getattr(mgr, "_svc", None), "query", None)
        if callable(query):
            try:
                records = query(
                    "SELECT app_id, tab_label, params FROM agent_open_apps "
                    "WHERE agent_id = ? ORDER BY opened_at LIMIT ?",
                    (agent_id, max_tabs),
                )
            except Exception:
                records = None
    return [_normalise_tab(r) for r in (records or [])]


def _prior_result(params: dict, handler: Optional[AppHandler]) -> Optional[dict]:
    """Explicit result wins; else read the last scan result back from our tab."""
    for key in ("result", "last_result", "scan_state"):
        explicit = _parse_obj(params.get(key))
        if explicit is not None and explicit.get("success") is not None:
            return explicit
    ctx = getattr(handler, "ctx", None)
    agent_id = str(params.get("agent_id", "") or "")
    tab_label = params.get("_tab_label") or params.get("tab_label")
    for tab in _live_tabs(ctx, agent_id):
        if tab.get("app_id") != _APP_ID:
            continue
        if tab_label and tab.get("tab_label") not in (None, tab_label):
            continue
        candidate = tab["params"].get("result")
        if candidate is None:
            candidate = tab["params"].get("scan_state")
        state = _parse_obj(candidate)
        if state is not None and state.get("success") is not None:
            return state
    return None


def execute_dead_symbol_scan(params: dict, cfg: dict,
                             handler: Optional[AppHandler] = None) -> dict:
    op = str(params.get("op") or "scan").strip().lower()
    if op not in _VALID_OPS:
        return _fail(f"unknown op: {op} (want {'|'.join(_VALID_OPS)})", op)

    if op == "clear":
        result = _empty_result("clear")
        result["hint"] = "scan state cleared; run op=scan to repopulate"
        return result

    if op == "list":
        prior = _prior_result(params, handler)
        if prior is None:
            return _fail("no scan result in tab state (run op=scan first)", op)
        prior = dict(prior)
        prior["op"] = "list"
        prior["past_action_summary"] = (
            f"dead_symbol_scan (list): dead={prior.get('symbol_count', 0)} "
            f"public={prior.get('public_count', 0)}"
        )
        return prior

    return _run_scan(params, cfg, op)


def _empty_result(op: str) -> dict:
    return {
        "success": True,
        "op": op,
        "files_scanned": 0, "definitions": 0, "symbol_count": 0,
        "dead": [], "kept": [], "public_count": 0, "safe_delete": False,
        "focus_params": {}, "impact_params": {}, "skipped": [],
        "truncated": False,
        "past_action_summary": f"dead_symbol_scan: {op} (empty)",
    }


# --------------------------------------------------------------------------- #
# interface + handler
# --------------------------------------------------------------------------- #
def generate_dead_symbol_scan_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    request_lines: list[str] = []
    if params.get("paths"):
        request_lines.append(f"  Paths: {params['paths']}")

    def success_lines(res: dict):
        lines = [
            f"  Files: {res.get('files_scanned', 0)}  Defs: {res.get('definitions', 0)}  "
            f"Dead: {res.get('symbol_count', 0)}  Public: {res.get('public_count', 0)}  "
            f"Safe: {'yes' if res.get('safe_delete') else 'no'}",
        ]
        rows: list[str] = []
        for r in res.get("dead", []):
            rows.append(
                f"{r.get('risk', '')} {r.get('file', '')}:{r.get('line', '')} "
                f"{r.get('kind', '')} {r.get('name', '')} (refs={r.get('refs', 0)})")
        for r in res.get("kept", []):
            rows.append(f"kept: {r.get('name', '')} ({r.get('reason', '')})")
        for r in res.get("skipped", []):
            rows.append(f"skip: {r.get('path', '')} ({r.get('reason', '')})")
        if rows:
            preview, pre_trunc, _, _ = truncate_lines(
                "\n".join(rows), max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS,
            )
            lines.append("")
            lines.extend("  " + line for line in preview.splitlines())
            if pre_trunc:
                lines.append("  ... (rows truncated)")
        fp = res.get("focus_params") or {}
        if fp:
            lines.append(f"  Next: {fp}")
        imp = res.get("impact_params") or {}
        if imp:
            lines.append(f"  Impact: {imp}")
        hint = res.get("hint")
        if hint:
            lines.append(f"  Hint: {hint}")
        if res.get("truncated"):
            lines.append("  (capped: files/symbols/rows/chars)")
        return lines

    return build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT,
    )


class DeadSymbolScanHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_dead_symbol_scan_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_dead_symbol_scan(params, cfg, self)

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "paths": params.get("paths", _DEFAULT_PATHS),
                    "agent_id": params.get("agent_id", ""),
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"dead_symbol_scan failed: {result.get('error', 'unknown error')}"
        return (
            f"dead_symbol_scan: files={result.get('files_scanned', 0)} "
            f"dead={result.get('symbol_count', 0)} "
            f"public={result.get('public_count', 0)} "
            f"safe={'yes' if result.get('safe_delete') else 'no'}"
        )
