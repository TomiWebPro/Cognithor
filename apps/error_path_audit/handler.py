"""error_path_audit — read-only AST error-path coverage auditor.

Parses path-guarded source and test files with ``ast`` (never imports or
executes them), collects each function's error constructs (``raise``,
``except`` handlers, ``finally``) and the exception-exercising patterns in
tests (``pytest.raises`` / ``assertRaises`` / ``assertRaisesRegex``), joins them
by symbol name into a bounded coverage verdict and hands a ready-to-paste
``test_scaffold`` raises-case request back to the coding loop.

Stateless: the result is echoed into this app's own tab via ``_update_tabs``.
No I/O beyond guarded reads, no writes/network/execution, no cross-app imports.
"""
from __future__ import annotations

import ast
import fnmatch
import glob
import json
import os
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import PathAccessError, path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "error_path_audit"
_DEFAULT_SOURCE = "*.py"
_DEFAULT_TESTS = "test_*.py,tests/**/*.py"
_DEFAULT_EXCLUDE_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    ".pytest_cache", ".mypy_cache", ".tox", "dist", "build",
}
_MAGIC = ("*", "?", "[")
_MAX_FILE_BYTES = 512 * 1024
_MAX_TOTAL_BYTES = 8 * 1024 * 1024
_MAX_FILES_CAP = 200
_MAX_SYMBOLS_CAP = 200
_MAX_ROWS_CAP = 100
_MAX_CHARS_CAP = 1000
_MAX_ERR_PER_FN = 8
_MAX_KINDS_PER_FN = 6
_MAX_PATTERNS = 400
_TRY_TYPES = (ast.Try, getattr(ast, "TryStar", ast.Try))
_INTERFACE_LINES = 50
_INTERFACE_CHARS = 4_000
_EMPTY_HINT = (
    'Not executed yet. Execute with {"source_paths":"*.py",'
    '"test_paths":"test_*.py,tests/**/*.py"}.'
)


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, max_chars: int = 200) -> str:
    if value is None:
        return ""
    return str(value).strip()[:max_chars]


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


def _within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except Exception:
        return False


def _has_magic(s: str) -> bool:
    return any(ch in s for ch in _MAGIC)


def _glob_anchor(pattern: str) -> tuple[str, str]:
    is_abs = pattern.startswith("/")
    parts = [p for p in pattern.replace("\\", "/").split("/") if p != ""]
    magic_at = len(parts)
    for i, part in enumerate(parts):
        if _has_magic(part):
            magic_at = i
            break
    rel = "/".join(parts[magic_at:])
    anchor = "/".join(parts[:magic_at])
    if is_abs:
        anchor = "/" + anchor
    if not anchor:
        anchor = "."
    return anchor, rel


def _fail(error: str) -> dict:
    return {
        "success": False, "op": "audit", "source_files": 0, "test_files": 0,
        "symbol_count": 0, "error_path_count": 0, "covered_count": 0,
        "untested_count": 0, "untested_error_paths": 0, "coverage_pct": 0,
        "rows": [], "issues": [], "scaffold_params": {}, "truncated": False,
        "error": error,
        "past_action_summary": f"error_path_audit failed: {error}",
    }


def _collect_paths(raw, cfg: dict, default: str, issues: list):
    """Resolve comma-separated paths/globs to guarded .py files.

    Path-guard denials raise (caller converts to a clean success=False error).
    Missing glob bases / files become issue rows.
    """
    base = str(cfg.get("working_dir") or ".").strip() or "."
    patterns = _split_names(raw if raw is not None and str(raw).strip() else default)
    files: list[str] = []
    seen: set[str] = set()

    def add(fp: str, root: str) -> None:
        fp = os.path.normpath(fp)
        if not os.path.isfile(fp):
            return
        if not _within(os.path.realpath(fp), root):
            return
        if fp in seen:
            return
        seen.add(fp)
        files.append(fp)

    excluded = set(_DEFAULT_EXCLUDE_DIRS)
    for pat in patterns:
        candidate = pat if os.path.isabs(pat) else os.path.join(base, pat)
        if _has_magic(candidate):
            anchor, rel = _glob_anchor(candidate)
            try:
                root = resolve_fs_path(anchor, app_config=cfg, default=base,
                                       must_exist=True, expect="dir")
            except PathAccessError:
                raise
            except Exception as exc:
                issues.append({"file": pat, "reason": _clean_str(str(exc), 200)})
                continue
            try:
                for fp in sorted(glob.glob(os.path.join(root, rel), recursive=True),
                                 key=str.lower):
                    add(fp, root)
            except Exception as exc:
                issues.append({"file": pat, "reason": _clean_str(str(exc), 200)})
        else:
            try:
                resolved = resolve_fs_path(candidate, app_config=cfg,
                                           default=base, must_exist=False)
            except PathAccessError:
                raise
            except Exception as exc:
                issues.append({"file": pat, "reason": _clean_str(str(exc), 200)})
                continue
            if os.path.isdir(resolved):
                for dirpath, dirnames, filenames in os.walk(
                        resolved, topdown=True, followlinks=False):
                    dirnames[:] = sorted(
                        (d for d in dirnames if d not in excluded), key=str.lower)
                    for name in sorted(filenames, key=str.lower):
                        if fnmatch.fnmatch(name, "*.py"):
                            add(os.path.join(dirpath, name), resolved)
            elif os.path.isfile(resolved):
                add(resolved, os.path.dirname(resolved) or resolved)
            else:
                issues.append({"file": pat, "reason": "path not found"})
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


def _signature(node, max_chars: int) -> str:
    if node is None:
        return ""
    a = node.args
    parts = [arg.arg for arg in getattr(a, "posonlyargs", [])]
    parts += [arg.arg for arg in a.args]
    if a.vararg:
        parts.append("*" + a.vararg.arg)
    elif a.kwonlyargs:
        parts.append("*")
    parts += [arg.arg for arg in a.kwonlyargs]
    if a.kwarg:
        parts.append("**" + a.kwarg.arg)
    sig, _, _ = truncate_text("(" + ", ".join(parts) + ")",
                              max_chars=max_chars, marker="...")
    return sig


def _dotted(node) -> str:
    parts = []
    cur = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        return ".".join(reversed(parts))
    return ""


def _error_types(node) -> list[str]:
    """Dotted exception type names from a raise/except expression, if any."""
    if node is None:
        return []
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, ast.Attribute):
        d = _dotted(node)
        return [d] if d else []
    if isinstance(node, ast.Tuple):
        out: list[str] = []
        for elt in node.elts:
            out.extend(_error_types(elt))
        return out
    if isinstance(node, ast.Call):  # ValueError("x")
        return _error_types(node.func)
    return []


def _iter_error_constructs(node):
    """Yield (kind, token, exc_types) within a function, skipping nested defs."""
    for sub in ast.iter_child_nodes(node):
        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(sub, ast.Raise):
            excs = _error_types(sub.exc)
            yield "raise", ("raise:" + "|".join(excs[:2]) if excs else "raise"), excs
        elif isinstance(sub, ast.ExceptHandler):
            excs = _error_types(sub.type)
            yield "except", ("except:" + "|".join(excs[:2]) if excs else "bare_except"), excs
        elif isinstance(sub, _TRY_TYPES) and sub.finalbody:
            yield "finally", "finally", []
        yield from _iter_error_constructs(sub)


def _collect_error_symbols(parsed, include_private: bool, max_symbols: int,
                           max_err: int, max_chars: int):
    """parsed: [(relpath, tree)] -> (symbols-by-qualname, truncated)."""
    symbols: dict = {}
    truncated = False

    def visible(name: str) -> bool:
        return bool(name) and (include_private or not name.startswith("_"))

    def add(leaf, qualname, relpath, line, node) -> None:
        nonlocal truncated
        if not visible(leaf) or qualname in symbols:
            return
        constructs = list(_iter_error_constructs(node))
        if not constructs:  # no error path -> not a row
            return
        kinds: list[str] = []
        for _, token, _ in constructs:
            if token not in kinds and len(kinds) < _MAX_KINDS_PER_FN:
                kinds.append(token)
        if len(constructs) > max_err:
            truncated = True
            constructs = constructs[:max_err]
        excs: set[str] = set()
        for _, _, es in constructs:
            excs.update(es)
        if len(symbols) >= max_symbols:
            truncated = True
            return
        symbols[qualname] = {
            "symbol": leaf, "qualname": qualname, "file": relpath, "line": line,
            "signature": _signature(node, max_chars), "error_kinds": kinds,
            "error_types": sorted(excs)[:10], "error_path_count": len(constructs),
        }

    for relpath, tree in parsed:
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                add(node.name, node.name, relpath, node.lineno, node)
            elif isinstance(node, ast.ClassDef):
                for member in node.body:
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        add(member.name, f"{node.name}.{member.name}",
                            relpath, member.lineno, member)
    return symbols, truncated


def _called_names(fn_node) -> set[str]:
    """Names a test body references: called funcs + passed symbols.

    ``pytest.raises(...): f(-1)`` names ``f`` as a call, while
    ``assertRaises(ValueError, f, -1)`` passes ``f`` as an argument — collect
    both shapes so the join can match a source symbol either way.
    """
    names: set[str] = set()

    def note(d: str) -> None:
        if not d:
            return
        names.add(d)
        if "." in d:
            names.add(d.rsplit(".", 1)[-1])

    for sub in ast.walk(fn_node):
        if isinstance(sub, ast.Call):
            note(_dotted(sub.func))
        elif isinstance(sub, ast.Name):
            note(sub.id)
        elif isinstance(sub, ast.Attribute):
            note(_dotted(sub))
    return names


def _collect_raise_patterns(parsed_tests, max_patterns: int, max_chars: int):
    """Return (pytest/unittest exception-exercising patterns, import tallies)."""
    patterns: list[dict] = []
    detected = {"pytest": 0, "unittest": 0}
    for relpath, tree in parsed_tests:
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top == "pytest":
                        detected["pytest"] += 1
                    elif top == "unittest":
                        detected["unittest"] += 1
            elif isinstance(node, ast.ImportFrom):
                top = (node.module or "").split(".")[0]
                if top == "pytest":
                    detected["pytest"] += 1
                elif top == "unittest":
                    detected["unittest"] += 1

        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            called = _called_names(fn)
            found: list[tuple] = []
            for sub in ast.walk(fn):
                if not isinstance(sub, ast.Call):
                    continue
                d = _dotted(sub.func)
                leaf = d.rsplit(".", 1)[-1] if d else ""
                if d == "pytest.raises" or d.endswith(".pytest.raises"):
                    excs: list[str] = []
                    for arg in sub.args[:1]:
                        excs.extend(_error_types(arg))
                    found.append(("pytest", excs))
                elif leaf in ("assertRaises", "assertRaisesRegex"):
                    excs = []
                    for arg in sub.args[:1]:
                        excs.extend(_error_types(arg))
                    found.append(("unittest", excs))
            for fw, excs in found:
                if len(patterns) >= max_patterns:
                    return patterns, detected
                evidence = fn.name + ("[" + "|".join(excs[:2]) + "]" if excs else "")
                patterns.append({
                    "framework": fw,
                    "test": _clean_str(evidence, max_chars),
                    "names": called,
                    "exc_types": set(excs),
                    "file": relpath,
                })
    return patterns, detected


def _cleared() -> dict:
    return {
        "success": True, "op": "clear", "source_files": 0, "test_files": 0,
        "symbol_count": 0, "error_path_count": 0, "covered_count": 0,
        "untested_count": 0, "untested_error_paths": 0, "coverage_pct": 0,
        "rows": [], "issues": [], "scaffold_params": {}, "truncated": False,
        "past_action_summary": "error_path_audit: cleared",
    }


def execute_error_path_audit(params: dict, cfg: dict,
                             handler: Optional[AppHandler] = None) -> dict:
    max_files = _coerce_int(
        params.get("max_files", cfg.get("max_files", 60)), 60, 1, _MAX_FILES_CAP)
    max_symbols = _coerce_int(
        params.get("max_symbols", cfg.get("max_symbols", 40)), 40, 1, _MAX_SYMBOLS_CAP)
    max_rows = _coerce_int(
        params.get("max_rows", cfg.get("max_rows", 20)), 20, 1, _MAX_ROWS_CAP)
    max_chars = _coerce_int(
        params.get("max_chars", cfg.get("max_chars", 200)), 200, 1, _MAX_CHARS_CAP)
    include_private = _as_bool(
        params.get("include_private", cfg.get("include_private", False)), False)
    fw_req = str(params.get("framework") or "auto").strip().lower()
    if fw_req not in ("pytest", "unittest", "auto"):
        fw_req = "auto"
    if str(params.get("op") or "audit").strip().lower() == "clear":
        return _cleared()

    issues: list = []
    try:
        source_files = _collect_paths(
            params.get("source_paths"), cfg, _DEFAULT_SOURCE, issues)
        test_files = _collect_paths(
            params.get("test_paths"), cfg, _DEFAULT_TESTS, issues)
    except Exception as exc:  # path-guard denial etc. -> clean failure
        out = path_error_result(exc, "")
        out.update(_fail(out.get("error", str(exc))))
        out["success"] = False
        return out

    truncated = False
    if len(source_files) > max_files or len(test_files) > max_files:
        truncated = True
    source_files = source_files[:max_files]
    test_files = test_files[:max_files]
    if not source_files:
        out = _fail("no source Python files found (check source_paths / working_dir)")
        out["issues"] = issues[:max_rows]
        return out

    total_bytes = 0

    def parse(files):
        nonlocal truncated, total_bytes
        parsed = []
        for fp in files:
            relpath = os.path.relpath(fp, cfg.get("working_dir") or ".")
            text, file_trunc, reason = _read_source(fp, _MAX_FILE_BYTES)
            truncated = truncated or file_trunc
            if text is None:
                if reason:
                    issues.append({"file": os.path.basename(fp),
                                   "reason": _clean_str(reason, max_chars)})
                continue
            total_bytes += len(text)
            if total_bytes > _MAX_TOTAL_BYTES:
                truncated = True
                break
            try:
                tree = ast.parse(text)  # parse only — never import/execute
            except SyntaxError as exc:
                issues.append({
                    "file": os.path.basename(fp),
                    "reason": _clean_str(
                        f"syntax error line {exc.lineno}: {exc.msg}", max_chars),
                })
                continue
            parsed.append((relpath, tree))
        return parsed

    src_parsed = parse(source_files)
    tst_parsed = parse(test_files)

    symbols, sym_trunc = _collect_error_symbols(
        src_parsed, include_private, max_symbols, _MAX_ERR_PER_FN, max_chars)
    truncated = truncated or sym_trunc
    patterns, detected = _collect_raise_patterns(tst_parsed, _MAX_PATTERNS, max_chars)
    active = patterns if fw_req == "auto" else [p for p in patterns
                                                if p["framework"] == fw_req]

    rows: list[dict] = []
    for rec in symbols.values():
        matched = [p for p in active
                   if rec["symbol"] in p["names"] or rec["qualname"] in p["names"]]
        if matched:
            rec_types = set(rec["error_types"])
            type_ok = any((not p["exc_types"]) or (not rec_types)
                          or (p["exc_types"] & rec_types) for p in matched)
            status = "covered" if type_ok else "partial"
            evidence = matched[0]["test"]
        else:
            status = "untested"
            evidence = (f"raise tests present, none reference {rec['symbol']}"
                        if active else "no exception-exercising test")
        rows.append({
            "symbol": rec["symbol"], "qualname": rec["qualname"],
            "file": rec["file"], "line": rec["line"],
            "error_kinds": rec["error_kinds"],
            "covered": status, "evidence": _clean_str(evidence, max_chars),
        })

    if not tst_parsed:
        issues.append({"file": "", "reason": "no_tests_found"})

    symbol_count = len(rows)
    covered_count = sum(1 for r in rows if r["covered"] == "covered")
    untested_count = sum(1 for r in rows if r["covered"] != "covered")
    error_path_count = sum(rec["error_path_count"] for rec in symbols.values())
    coverage_pct = round(100 * covered_count / symbol_count) if symbol_count else 0

    if len(rows) > max_rows or len(issues) > max_rows:
        truncated = True

    framework_out = fw_req
    if fw_req == "auto":
        if detected["pytest"] > detected["unittest"]:
            framework_out = "pytest"
        elif detected["unittest"] > detected["pytest"]:
            framework_out = "unittest"

    # ready-to-paste hand-off: top uncovered (untested first, then partial) symbols.
    uncovered = [r for r in rows if r["covered"] == "untested"] + \
                [r for r in rows if r["covered"] == "partial"]
    by_qual = {r["qualname"]: r for r in rows}
    top = uncovered[:min(3, max_rows)]
    code_list = []
    for r in top:
        rec = symbols.get(r["qualname"], {})
        code_list.append({
            "name": r["symbol"], "signature": rec.get("signature", ""),
            "file": r["file"], "line": r["line"], "error_kinds": r["error_kinds"],
        })
    code_json, json_trunc, _ = truncate_text(
        json.dumps(code_list, ensure_ascii=False, separators=(",", ":")),
        max_chars=max(400, max_chars * 4), marker="...",
    )
    truncated = truncated or json_trunc
    scaffold_params = {
        "code_json": code_json, "framework": "pytest",
        "case_kinds": ["raises"],
    }

    result = {
        "success": True, "op": "audit", "source_files": len(src_parsed),
        "test_files": len(tst_parsed), "symbol_count": symbol_count,
        "error_path_count": error_path_count, "covered_count": covered_count,
        "untested_count": untested_count, "untested_error_paths": untested_count,
        "coverage_pct": coverage_pct, "framework": framework_out,
        "rows": rows[:max_rows], "issues": issues[:max_rows],
        "scaffold_params": scaffold_params, "truncated": truncated,
        "past_action_summary": (
            f"error_path_audit: untested={untested_count}/{error_path_count} "
            f"symbols={symbol_count} coverage={coverage_pct}%"
            + (" (truncated)" if truncated else "")
        ),
    }
    return result


def generate_error_path_audit_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    request_lines: list[str] = []
    if params.get("source_paths"):
        request_lines.append(f"  Sources: {params['source_paths']}")
    if params.get("test_paths"):
        request_lines.append(f"  Tests: {params['test_paths']}")
    if params.get("framework"):
        request_lines.append(f"  Framework: {params['framework']}")

    def success_lines(res: dict):
        lines = [
            f"  Symbols: {res.get('symbol_count', 0)}  "
            f"Error paths: {res.get('error_path_count', 0)}  "
            f"Covered: {res.get('covered_count', 0)}  "
            f"Untested: {res.get('untested_count', 0)}  "
            f"Coverage: {res.get('coverage_pct', 0)}%",
        ]
        row_lines = [
            f"{r.get('symbol', '')} [{r.get('covered', '')}] "
            f"{','.join(r.get('error_kinds', [])[:4])} — {r.get('evidence', '')} "
            f"({r.get('file', '')}:{r.get('line', '')})"
            for r in res.get("rows", [])
        ]
        row_lines += [
            f"issue: {r.get('file', '')} {r.get('reason', '')}"
            for r in res.get("issues", [])
        ]
        if row_lines:
            preview, pre_trunc, _, _ = truncate_lines(
                "\n".join(row_lines), max_lines=_INTERFACE_LINES,
                max_chars=_INTERFACE_CHARS,
            )
            lines.append("")
            lines.extend("  " + line for line in preview.splitlines())
            if pre_trunc:
                lines.append("  ... (rows truncated)")
        sp = res.get("scaffold_params") or {}
        if sp:
            hint, _, _ = truncate_text(
                json.dumps(sp, ensure_ascii=False, separators=(",", ":")),
                max_chars=300, marker="...",
            )
            lines.append(f"  Next: {hint}")
        if res.get("truncated"):
            lines.append("  (capped: files/symbols/rows/chars)")
        return lines

    return build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT,
    )


class ErrorPathAuditHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_error_path_audit_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_error_path_audit(params, cfg, self)

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "source_paths": params.get("source_paths", _DEFAULT_SOURCE),
                    "test_paths": params.get("test_paths", _DEFAULT_TESTS),
                    "framework": params.get("framework", "auto"),
                    "agent_id": params.get("agent_id", ""),
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"error_path_audit failed: {result.get('error', 'unknown error')}"
        return (
            f"error_path_audit: untested={result.get('untested_count', 0)} "
            f"symbols={result.get('symbol_count', 0)} "
            f"coverage={result.get('coverage_pct', 0)}%"
        )
