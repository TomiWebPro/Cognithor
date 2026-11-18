"""complexity_audit — deterministic, read-only AST complexity auditor.

Parses (never imports or executes) path-guarded working-dir ``.py`` files or
bounded inline sources, computes per-function cyclomatic complexity, max
nesting, statement and argument counts, and emits capped ranked hotspots with
risk-band counts, a ``clean`` flag and ready-to-paste ``change_impact`` /
``code_outline`` / ``read_from_file`` params. Results are echoed into this
app's own tab via ``_update_tabs`` (tab-authoritative — no process global).
Pure stdlib, read-only: no shell, writes, network or execution of scanned code.
Imports only core.app.app_manager.AppHandler and apps._lib.*.
"""
from __future__ import annotations

import ast
import json
import os
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import PathAccessError, path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "complexity_audit"
_VALID_OPS = ("audit", "clear")
_EXCLUDE_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    ".pytest_cache", ".mypy_cache", ".tox", "dist", "build",
}
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_NESTED_NODES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try,
                 ast.With, ast.AsyncWith)
_MAX_FILE_BYTES = 512 * 1024
_MAX_TOTAL_BYTES = 8 * 1024 * 1024
_MAX_FILES_CAP = 40
_MAX_ROWS_CAP = 60
_MAX_CHARS_CAP = 500
_INTERFACE_LINES = 50
_INTERFACE_CHARS = 4_000
_EMPTY_HINT = ('Not executed yet. Execute with {"op":"audit","paths":["a.py"]} '
               '(or "sources").')


# --------------------------------------------------------------------------- #
# small coercion / parsing helpers
# --------------------------------------------------------------------------- #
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
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "y", "on"):
        return True
    if text in ("0", "false", "no", "n", "off", ""):
        return False
    return default


def _clean(value, max_chars: int = 260) -> str:
    text = str(value) if value is not None else ""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text).strip()
    out, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return out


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


def _parse_list(raw, field: str) -> list:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return []
    parsed = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"{field} must be a JSON list: {exc}") from exc
    if not isinstance(parsed, (list, tuple)):
        raise ValueError(f"{field} must be a JSON list")
    return list(parsed)


def _parse_sources(raw) -> list[dict]:
    out: list[dict] = []
    for item in _parse_list(raw, "sources"):
        if not isinstance(item, dict):
            raise ValueError("sources entries must be {name, code} objects")
        name, code = item.get("name"), item.get("code")
        if not isinstance(name, str) or not isinstance(code, str):
            raise ValueError("sources entries must be {name, code} strings")
        out.append({"name": name, "code": code})
    return out


def _parse_paths(raw) -> list[str]:
    out: list[str] = []
    for item in _parse_list(raw, "paths"):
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


def _parse_thresholds(raw) -> tuple[int, int]:
    obj = _parse_obj(raw)
    if obj is None:
        raise ValueError("thresholds must be an object or JSON object string")
    try:
        high = int(obj.get("high", 11))
        medium = int(obj.get("medium", 6))
    except (TypeError, ValueError) as exc:
        raise ValueError("thresholds.high/medium must be integers") from exc
    if not (1 <= medium <= high <= 100):
        raise ValueError("thresholds must satisfy 1 <= medium <= high <= 100")
    return medium, high


# --------------------------------------------------------------------------- #
# guarded file discovery + reading
# --------------------------------------------------------------------------- #
def _within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except Exception:
        return False


def _collect_paths(paths: list[str], base: str, cfg: dict,
                   skipped: list, max_chars: int) -> list[str]:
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
        rp = _clean(raw, 2000)  # never mangle a path with the per-field char cap
        if not rp:
            continue
        candidate = rp if os.path.isabs(rp) else os.path.join(base, rp)
        resolved = resolve_fs_path(candidate, app_config=cfg,
                                   default=base, must_exist=False)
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
# deterministic AST measurement (parse only — never executed)
# --------------------------------------------------------------------------- #
def _cyclomatic(node) -> int:
    score = 1
    for n in ast.walk(node):
        if isinstance(n, ast.If):
            score += 1
        elif isinstance(n, (ast.For, ast.AsyncFor, ast.While)):
            score += 1
        elif isinstance(n, ast.IfExp):
            score += 1
        elif isinstance(n, ast.BoolOp):
            score += len(n.values) - 1
        elif isinstance(n, ast.comprehension):
            score += len(n.ifs)
        elif isinstance(n, ast.Try):
            score += len(n.handlers)
        elif isinstance(n, ast.Assert):
            score += 1
        elif hasattr(ast, "Match") and isinstance(n, ast.Match):
            score += max(0, len(n.cases) - 1)
    return score


def _max_nesting(node) -> int:
    best = 0

    def visit(n, depth: int) -> None:
        nonlocal best
        for child in ast.iter_child_nodes(n):
            if isinstance(child, _NESTED_NODES):
                visit(child, depth + 1)
                if depth + 1 > best:
                    best = depth + 1
            else:
                visit(child, depth)

    visit(node, 0)
    return best


def _statement_count(node) -> int:
    count = 0
    for stmt in getattr(node, "body", []):
        for n in ast.walk(stmt):
            if isinstance(n, ast.stmt):
                count += 1
    return count


def _arg_count(node) -> int:
    a = node.args
    count = len(getattr(a, "posonlyargs", [])) + len(a.args) + len(a.kwonlyargs)
    if a.vararg:
        count += 1
    if a.kwarg:
        count += 1
    return count


def _iter_functions(tree):
    """Yield (node, qualname) for every function/method, tracking class scope."""
    out: list[tuple] = []

    def visit(node, classes: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                visit(child, classes + [child.name])
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.append((child, ".".join(classes + [child.name])))
                visit(child, classes)
            else:
                visit(child, classes)

    visit(tree, [])
    return out


def _measure(tree, include_private: bool, medium: int, high: int,
             max_chars: int) -> list[dict]:
    rows: list[dict] = []
    for node, qualname in _iter_functions(tree):
        name = node.name
        if name.startswith("_") and not include_private:
            continue
        cx = _cyclomatic(node)
        nest = _max_nesting(node)
        stmts = _statement_count(node)
        argc = _arg_count(node)
        risk = "high" if cx >= high else ("medium" if cx >= medium else "low")
        rows.append({
            "file": "",
            "line": int(getattr(node, "lineno", 0) or 0),
            "name": _clean(name, max_chars),
            "qualname": _clean(qualname, max_chars),
            "complexity": cx,
            "nesting": nest,
            "statements": stmts,
            "args": argc,
            "risk": risk,
            "reason": _clean(f"cyclomatic={cx}, nesting {nest}, {stmts} statements",
                             max_chars),
        })
    return rows


# --------------------------------------------------------------------------- #
# core execution
# --------------------------------------------------------------------------- #
def _fail(error: str, op: str = "audit", thresholds: Optional[dict] = None) -> dict:
    return {
        "success": False,
        "op": op,
        "files_scanned": 0, "functions": 0, "rows": [],
        "counts": {"high": 0, "medium": 0, "low": 0},
        "clean": True, "top_hint": "", "outline_hint": "", "focus_hint": "",
        "thresholds_used": thresholds or {"high": 11, "medium": 6},
        "truncated": False, "error": error,
        "past_action_summary": f"complexity_audit failed: {error}",
    }


def _empty_result(op: str, thresholds: dict) -> dict:
    return {
        "success": True,
        "op": op,
        "files_scanned": 0, "functions": 0, "rows": [],
        "counts": {"high": 0, "medium": 0, "low": 0},
        "clean": True, "top_hint": "", "outline_hint": "", "focus_hint": "",
        "thresholds_used": thresholds, "truncated": False,
        "hint": "audit state cleared; run op=audit to repopulate",
        "past_action_summary": f"complexity_audit: {op} (empty)",
    }


def _run_audit(params: dict, cfg: dict, op: str) -> dict:
    try:
        medium, high = _parse_thresholds(
            params.get("thresholds", cfg.get("thresholds", {})))
    except ValueError as exc:
        return _fail(str(exc), op)
    thresholds_used = {"high": high, "medium": medium}

    include_private = _coerce_bool(
        params.get("include_private", cfg.get("include_private", False)))
    max_files = _coerce_int(params.get("max_files", cfg.get("max_files", 20)), 20, 1, _MAX_FILES_CAP)
    max_rows = _coerce_int(params.get("max_rows", cfg.get("max_rows", 20)), 20, 1, _MAX_ROWS_CAP)
    max_chars = _coerce_int(params.get("max_chars", cfg.get("max_chars", 240)), 240, 1, _MAX_CHARS_CAP)
    base = str(params.get("working_dir") or cfg.get("working_dir") or ".").strip() or "."

    try:
        paths = _parse_paths(params.get("paths", cfg.get("paths", [])))
        inline = _parse_sources(params.get("sources", cfg.get("sources", [])))
    except ValueError as exc:
        return _fail(str(exc), op, thresholds_used)

    if not inline and not paths:
        return _fail("no sources or paths supplied; pass sources=[{name,code}] or paths=[...]",
                     op, thresholds_used)

    skipped: list[dict] = []
    truncated = False
    parsed: list[tuple[str, str, str]] = []  # (display name, source text, abs path or "")

    if inline:
        # Offline path: never touch the filesystem when inline sources are given.
        for src in inline:
            parsed.append((_clean(src["name"], max_chars), src["code"], ""))
    else:
        try:
            files = _collect_paths(paths, base, cfg, skipped, max_chars)
        except (PathAccessError, Exception) as exc:
            out = path_error_result(exc, "")
            out.update(_fail(out.get("error", str(exc)), op, thresholds_used))
            out["success"] = False
            return out
        total_bytes = 0
        for fp in files:
            text, file_trunc, reason = _read_source(fp, _MAX_FILE_BYTES)
            truncated = truncated or file_trunc
            if text is None:
                if reason:
                    skipped.append({"path": _display_path(fp, base),
                                    "reason": _clean(reason, max_chars)})
                continue
            total_bytes += len(text)
            if total_bytes > _MAX_TOTAL_BYTES:
                truncated = True
                break
            parsed.append((_display_path(fp, base), text, fp))

    if len(parsed) > max_files:
        truncated = True
        parsed = parsed[:max_files]

    all_rows: list[dict] = []
    for rel, text, abspath in parsed:
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            skipped.append({
                "path": rel,
                "reason": _clean(f"syntax error line {exc.lineno}: {exc.msg}", max_chars),
            })
            continue
        for row in _measure(tree, include_private, medium, high, max_chars):
            row["file"] = rel
            row["_abspath"] = abspath
            all_rows.append(row)

    counts = {"high": 0, "medium": 0, "low": 0}
    for row in all_rows:
        counts[row["risk"]] = counts.get(row["risk"], 0) + 1

    all_rows.sort(key=lambda r: (-r["complexity"], -r["nesting"], r["line"],
                                 r["file"], r["name"]))
    rows = all_rows[:max_rows]
    if len(all_rows) > len(rows):
        truncated = True
    clean = counts["high"] == 0

    top_hint = ""
    outline_hint = ""
    focus_hint = ""
    if rows:
        top = rows[0]
        target_path = top.get("_abspath") or os.path.join(base, top["file"])
        top_hint = json.dumps({
            "app_id": "change_impact",
            "action": {"target": top["name"],
                       "paths": os.path.basename(target_path),
                       "working_dir": os.path.dirname(target_path) or base},
        }, ensure_ascii=False)
        outline_hint = json.dumps({
            "app_id": "code_outline",
            "action": {"mode": "outline", "path": target_path},
        }, ensure_ascii=False)
        focus_hint = json.dumps({
            "app_id": "read_from_file",
            "action": {"filePath": target_path, "max_chars": 2000},
        }, ensure_ascii=False)
    else:
        hint = "no functions matched (try include_private=true or different paths)"
        top_hint = json.dumps({"app_id": "change_impact", "action": {"target": "", "hint": hint}},
                              ensure_ascii=False)
        focus_hint = hint
    for row in rows:
        row.pop("_abspath", None)

    summary = (
        f"complexity_audit: files={len(parsed)} funcs={len(all_rows)} "
        f"high={counts['high']} clean={'yes' if clean else 'no'}"
        + (" (truncated)" if truncated else "")
    )
    return {
        "success": True,
        "op": op,
        "files_scanned": len(parsed),
        "functions": len(all_rows),
        "rows": rows,
        "counts": counts,
        "clean": clean,
        "top_hint": top_hint,
        "outline_hint": outline_hint,
        "focus_hint": focus_hint,
        "thresholds_used": thresholds_used,
        "truncated": truncated,
        "skipped": skipped,
        "past_action_summary": summary,
    }


def execute_complexity_audit(params: dict, cfg: dict,
                             handler: Optional[AppHandler] = None) -> dict:
    op = str(params.get("op") or "audit").strip().lower()
    if op not in _VALID_OPS:
        return _fail(f"unknown op: {op} (want {'|'.join(_VALID_OPS)})", op)
    if op == "clear":
        try:
            medium, high = _parse_thresholds(
                params.get("thresholds", cfg.get("thresholds", {})))
            thresholds = {"high": high, "medium": medium}
        except ValueError:
            thresholds = {"high": 11, "medium": 6}
        return _empty_result("clear", thresholds)
    return _run_audit(params, cfg, op)


# --------------------------------------------------------------------------- #
# interface + handler
# --------------------------------------------------------------------------- #
def generate_complexity_audit_interface(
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
        counts = res.get("counts", {}) or {}
        lines = [
            f"  Files: {res.get('files_scanned', 0)}  Functions: {res.get('functions', 0)}  "
            f"High: {counts.get('high', 0)}  Medium: {counts.get('medium', 0)}  "
            f"Clean: {'yes' if res.get('clean') else 'no'}",
        ]
        rows: list[str] = []
        for r in res.get("rows", []):
            rows.append(
                f"{r.get('risk', '')} {r.get('qualname', '')} "
                f"c={r.get('complexity', 0)} n={r.get('nesting', 0)} "
                f"{r.get('file', '')}:{r.get('line', '')} ({r.get('reason', '')})")
        for s in res.get("skipped", []):
            rows.append(f"skip: {s.get('path', '')} ({s.get('reason', '')})")
        if rows:
            preview, pre_trunc, _, _ = truncate_lines(
                "\n".join(rows), max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS,
            )
            lines.append("")
            lines.extend("  " + line for line in preview.splitlines())
            if pre_trunc:
                lines.append("  ... (rows truncated)")
        if res.get("top_hint"):
            lines.append(f"  Next: {res['top_hint']}")
        if res.get("outline_hint"):
            lines.append(f"  Outline: {res['outline_hint']}")
        if res.get("focus_hint"):
            lines.append(f"  Focus: {res['focus_hint']}")
        hint = res.get("hint")
        if hint:
            lines.append(f"  Hint: {hint}")
        if res.get("truncated"):
            lines.append("  (capped: files/rows/chars)")
        return lines

    return build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT,
    )


class ComplexityAuditHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_complexity_audit_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_complexity_audit(params, cfg, self)

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "agent_id": params.get("agent_id", ""),
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"complexity_audit failed: {result.get('error', 'unknown error')}"
        counts = result.get("counts", {}) or {}
        return (
            f"complexity_audit: {result.get('op', 'audit')} -> "
            f"files={result.get('files_scanned', 0)} funcs={result.get('functions', 0)} "
            f"high={counts.get('high', 0)} "
            f"clean={'yes' if result.get('clean') else 'no'}"
        )
