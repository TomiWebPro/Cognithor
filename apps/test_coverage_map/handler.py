"""test_coverage_map — read-only AST test-coverage mapper.

Parses path-guarded source and test files with ``ast`` (never imports or
executes them), collects the public symbols each source file defines and the
symbol names referenced by each test, joins them into a bounded
symbol -> {covered, referenced_by} map and hands a ready-to-paste skeleton
request to ``test_scaffold``. Stateless: the result is echoed into this app's
own tab via ``_update_tabs``. No I/O beyond guarded reads, no writes/network.
"""
from __future__ import annotations

import ast
import fnmatch
import glob
import json
import os
from typing import Optional

from apps._lib.interface import build_interface, tab_result, action_summary
from apps._lib.output import truncate_lines, truncate_text, mark_truncated, preview_lines
from apps._lib.path_guard import (PathAccessError, path_error_result, resolve_fs_path,
                                  service_path_error)
from core.app.app_manager import AppHandler
from apps._lib.results import failure_result

_APP_ID = "test_coverage_map"
_DEFAULT_SOURCE = "*.py"
_DEFAULT_TESTS = "test_*.py,tests/**/*.py"
# #221: local stand-in for gate-owned apps/_lib/scan.py::collect_source_paths.
# Canonical exclude set; gate owns the shared copy (see proposals/_lib-requests.md).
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
_MAX_REFS_PER_SYMBOL = 20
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


# #166: local stand-in for apps/_lib/params.py::split_list (gate owns _lib/).
# All four live copies share this one core; thin wrappers preserve each call
# site's return type (list here, set in code_grep/code_outline). See
# proposals/_lib-requests.md for the shared-helper request.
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


def _split_names(value) -> list[str]:
    return _split_names_core(value)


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
    """True if s contains a glob metacharacter.

    Local stand-in until gate lands apps._lib.fs.has_glob_magic (issue #141).
    """
    return any(ch in s for ch in _MAGIC)


def _glob_anchor(pattern: str) -> tuple[str, str]:
    """Split a glob pattern into a non-glob anchor dir and a relative glob.

    Local stand-in until gate lands apps._lib.fs.split_glob_anchor (issue #141).
    """
    is_abs = pattern.startswith("/")
    parts = [p for p in pattern.replace("\\", "/").split("/") if p != ""]
    magic_at = len(parts)
    for i, part in enumerate(parts):
        if _has_magic(part):
            magic_at = i
            break
    anchor_parts = parts[:magic_at]
    rel = "/".join(parts[magic_at:])
    anchor = "/".join(anchor_parts)
    if is_abs:
        anchor = "/" + anchor
    if not anchor:
        anchor = "."
    return anchor, rel


def _fail(error: str) -> dict:
    return failure_result("test_coverage_map", error,
                          defaults={"source_files": 0, "test_files": 0, "symbol_count": 0, "covered_count": 0, "untested_count": 0, "coverage_pct": 0, "untested": [], "covered": [], "orphan_tests": [], "issues": [], "scaffold_params": {}},
                          summary=f"test_coverage_map failed: {error}")


def _collect_paths(raw, cfg: dict, default: str, issues: list,
                   max_files: int | None = None):
    """Resolve comma-separated paths/globs to guarded .py files.

    Path-guard denials raise (caller converts to a clean success=False error).
    Missing glob bases / files become issue rows. Returns (files, truncated);
    the cap is enforced *during* discovery, never after a full-tree walk
    (issue #221, local stand-in until gate lands the shared walker).
    """
    base = str(cfg.get("working_dir") or ".").strip() or "."
    patterns = _split_names(raw if raw is not None and str(raw).strip() else default)
    files: list[str] = []
    seen: set[str] = set()
    truncated = False

    def add(fp: str, root: str) -> None:
        nonlocal truncated
        fp = os.path.normpath(fp)
        if not os.path.isfile(fp):
            return
        if not _within(os.path.realpath(fp), root):
            return
        if fp in seen:
            return
        if max_files is not None and len(files) >= max_files:
            truncated = True
            return
        # Issue #534: deny service-owned/credential paths for collected files.
        if service_path_error(os.path.realpath(fp)):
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
            except Exception as exc:  # missing glob base -> issue, keep going
                issues.append({"file": pat, "reason": _clean_str(str(exc), 200)})
                continue
            try:
                matches = glob.glob(os.path.join(root, rel), recursive=True)
                for fp in sorted(matches, key=str.lower):
                    if truncated:
                        break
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
                    if truncated:
                        break
                    dirnames[:] = sorted(
                        (d for d in dirnames if d not in excluded), key=str.lower)
                    for name in sorted(filenames, key=str.lower):
                        if truncated:
                            break
                        if fnmatch.fnmatch(name, "*.py"):
                            add(os.path.join(dirpath, name), resolved)
            elif os.path.isfile(resolved):
                add(resolved, os.path.dirname(resolved) or resolved)
            else:
                issues.append({"file": pat, "reason": "path not found"})
    return files, truncated


def _read_source(fp: str, byte_cap: int):
    """Return (text or None, truncated, skip_reason)."""
    # Issue #534: deny service-owned/credential paths before any byte read.
    _denied = service_path_error(os.path.realpath(fp))
    if _denied:
        return None, True, _denied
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


# #160 stand-in: gate lands apps/_lib/ast_utils.py::signature; drop local copy.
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
    sig = "(" + ", ".join(parts) + ")"
    sig, _, _ = truncate_text(sig, max_chars=max_chars, marker="...")
    return sig


def _collect_symbols(parsed, include_private: bool, max_symbols: int, max_chars: int):
    """parsed: [(relpath, tree)]. Returns (symbols-by-qualname, truncated)."""
    from apps._lib.ast_utils import collect_symbols
    symbols: dict = {}
    truncated = False
    for relpath, tree in parsed:
        budget = max(0, max_symbols - len(symbols))
        rows, trunc = collect_symbols(
            tree, include_private=include_private, max_symbols=max_symbols,
            sig_fn=lambda node: _signature(
                node if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else None,
                max_chars),
            leaf_visibility=True, exclude=set(symbols), budget=budget,
        )
        truncated = truncated or trunc
        for s in rows:
            symbols[s["name"]] = {
                "symbol": s["name"].split(".")[-1], "qualname": s["name"],
                "file": relpath, "line": s["line"], "signature": s["sig"],
            }
    return symbols, truncated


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


def _collect_test_refs(parsed_tests, symbols: dict, min_import_refs: bool):
    """Return (refs: name -> capped locations, orphan_tests: list)."""
    known = set()
    for rec in symbols.values():
        known.add(rec["symbol"])
        known.add(rec["qualname"])

    refs: dict = {}

    def note(name: str, loc: str) -> None:
        if name not in known:
            return
        bucket = refs.setdefault(name, [])
        if loc not in bucket and len(bucket) < _MAX_REFS_PER_SYMBOL:
            bucket.append(loc)

    orphans: list = []
    for relpath, tree in parsed_tests:
        import_names = []
        if min_import_refs:
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        import_names.append(alias.asname or alias.name.split(".")[0])
                elif isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        import_names.append(alias.asname or alias.name)
        for name in import_names:
            note(name, f"{relpath}::<module>")

        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            body_names = set()
            for sub in ast.walk(node):
                if isinstance(sub, ast.Name):
                    body_names.add(sub.id)
                elif isinstance(sub, ast.Attribute):
                    dotted = _dotted(sub)
                    if dotted:
                        body_names.add(dotted)
                    body_names.add(sub.attr)
            hit = False
            for name in body_names:
                if name in known:
                    hit = True
                    note(name, f"{relpath}::{node.name}")
            if not hit:
                orphans.append({
                    "file": relpath, "test": node.name,
                    "reason": "no_known_symbol_reference",
                })
    return refs, orphans


def execute_test_coverage_map(params: dict, cfg: dict,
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
    min_import_refs = _as_bool(params.get("min_import_refs", 1), True)

    issues: list = []
    try:
        source_files, src_tr = _collect_paths(
            params.get("source_paths"), cfg, _DEFAULT_SOURCE, issues,
            max_files=max_files)
        test_files, test_tr = _collect_paths(
            params.get("test_paths"), cfg, _DEFAULT_TESTS, issues,
            max_files=max_files)
    except Exception as exc:  # path-guard denial, etc. -> clean failure
        out = path_error_result(exc, "")
        out.update(_fail(out.get("error", str(exc))))
        out["success"] = False
        return out

    truncated = src_tr or test_tr
    source_files = source_files[:max_files]
    test_files = test_files[:max_files]
    if not source_files:
        out = _fail("no source Python files found (check source_paths / working_dir)")
        out["issues"] = issues[:max_rows]
        return out

    total_bytes = 0

    def parse(files, root_kind):
        nonlocal truncated, total_bytes
        parsed = []
        for fp in files:
            relpath = os.path.relpath(fp, cfg.get("working_dir") or ".") \
                if root_kind == "display" else os.path.basename(fp)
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

    src_parsed = parse(source_files, "display")
    tst_parsed = parse(test_files, "display")

    symbols, sym_trunc = _collect_symbols(
        src_parsed, include_private, max_symbols, max_chars)
    truncated = truncated or sym_trunc
    refs, orphans_all = _collect_test_refs(tst_parsed, symbols, min_import_refs)

    covered_all = []
    untested_all = []
    for rec in symbols.values():
        matched = refs.get(rec["qualname"]) or refs.get(rec["symbol"]) or []
        if matched:
            covered_all.append({
                "symbol": rec["symbol"], "qualname": rec["qualname"],
                "file": rec["file"], "line": rec["line"],
                "referenced_by": matched[:max_rows],
            })
        else:
            untested_all.append({
                "symbol": rec["symbol"], "qualname": rec["qualname"],
                "file": rec["file"], "line": rec["line"],
                "signature": rec["signature"],
                "reason": "no_test_reference",
            })

    if not tst_parsed:
        issues.append({"file": "", "reason": "no_tests_found"})

    symbol_count = len(symbols)
    covered_count = len(covered_all)
    untested_count = len(untested_all)
    coverage_pct = round(100 * covered_count / symbol_count) if symbol_count else 0

    if len(covered_all) > max_rows or len(untested_all) > max_rows \
            or len(orphans_all) > max_rows or len(issues) > max_rows:
        truncated = True

    # ready-to-paste hand-off: the highest-value (first) untested symbols.
    top = untested_all[:min(3, max_rows)]
    code_list = [
        {"name": r["symbol"], "signature": r["signature"],
         "file": r["file"], "line": r["line"]}
        for r in top
    ]
    code_json, json_trunc, _ = truncate_text(
        json.dumps(code_list, ensure_ascii=False, separators=(",", ":")),
        max_chars=max(400, max_chars * 4), marker="...",
    )
    truncated = truncated or json_trunc
    scaffold_params = {
        "code_json": code_json,
        "framework": "pytest",
        "case_kinds": "happy,none_empty,boundary,raises",
    }

    result = {
        "success": True,
        "source_files": len(src_parsed),
        "test_files": len(tst_parsed),
        "symbol_count": symbol_count,
        "covered_count": covered_count,
        "untested_count": untested_count,
        "coverage_pct": coverage_pct,
        "untested": untested_all[:max_rows],
        "covered": covered_all[:max_rows],
        "orphan_tests": orphans_all[:max_rows],
        "issues": issues[:max_rows],
        "scaffold_params": scaffold_params,
        "truncated": truncated,
        "past_action_summary": mark_truncated(
            f"test_coverage_map: coverage={coverage_pct}% untested={untested_count} "
            f"tests={len(tst_parsed)}",
            truncated
        ),
    }
    return result


def generate_test_coverage_map_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = tab_result(params)

    request_lines: list[str] = []
    if params.get("source_paths"):
        # Issue #470: cap the display; execute keeps the full value.
        request_lines.append(f"  Sources: {_clean_str(params['source_paths'], 200)}")
    if params.get("test_paths"):
        request_lines.append(f"  Tests: {_clean_str(params['test_paths'], 200)}")

    def success_lines(res: dict):
        lines = [
            f"  Symbols: {res.get('symbol_count', 0)}  "
            f"Covered: {res.get('covered_count', 0)}  "
            f"Untested: {res.get('untested_count', 0)}  "
            f"Coverage: {res.get('coverage_pct', 0)}%  "
            f"Tests: {res.get('test_files', 0)}",
        ]
        rows = [
            f"untested: {r.get('qualname', '')} ({r.get('file', '')}:{r.get('line', '')})"
            for r in (res.get("untested", []) or [])[:50]  # Issue #547
        ]
        rows += [
            f"covered: {r.get('qualname', '')} ({r.get('file', '')}:{r.get('line', '')}) "
            f"<- {','.join(r.get('referenced_by', [])[:2])}"
            for r in (res.get("covered", []) or [])[:50]  # Issue #547
        ]
        rows += [
            f"orphan: {r.get('file', '')} {r.get('test', '')}"
            for r in (res.get("orphan_tests", []) or [])[:50]  # Issue #547
        ]
        if rows:
            lines.extend(preview_lines(rows, max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS,
                         blank=True, marker="  ... (rows truncated)"))
        sp = res.get("scaffold_params") or {}
        if sp:
            hint, _, _ = truncate_text(
                json.dumps(sp, ensure_ascii=False, separators=(",", ":")),
                max_chars=300, marker="...",
            )
            lines.append(f"  Scaffold: {hint}")
        if res.get("issues"):
            lines.append(f"  Issues: {len(res['issues'])}")
        if res.get("truncated"):
            lines.append("  (capped: files/symbols/rows/chars)")
        return lines

    rendered = build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT,
    )
    # Issue #470: final backstop so no other field can bypass the caps.
    out, _, _, _ = truncate_lines(rendered, max_lines=50, max_chars=8000)
    return out


class TestCoverageMapHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_test_coverage_map_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_test_coverage_map(params, cfg, self)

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
                    "agent_id": params.get("agent_id", ""),
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return action_summary(result, "test_coverage_map", (
            f"test_coverage_map: coverage={result.get('coverage_pct', 0)}% "
            f"untested={result.get('untested_count', 0)} "
            f"tests={result.get('test_files', 0)}"
        ))
