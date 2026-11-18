"""dep_guard — read-only AST import-policy + cycle guard.

Parses path-guarded ``.py`` files with ``ast`` (never imports or executes
them), classifies each import under Cognithor's binding extension-only rule
(stdlib + ``core.app.app_manager`` + ``apps._lib.*`` allowed; app-to-app,
core-to-apps and apps-to-core-internals flagged), detects import cycles within
the scanned module set, and hands a ready-to-paste ``read_from_file`` focus
hint to the first offending file. Stateless: the result is echoed into this
app's own tab via ``_update_tabs``. No I/O beyond guarded reads, no writes,
no network, no shell.
"""
from __future__ import annotations

import ast
import fnmatch
import glob
import os
import sys
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "dep_guard"
_DEFAULT_PATHS = "*.py,apps/**/*.py,core/**/*.py"
_DEFAULT_APP_ROOTS = "apps"
_DEFAULT_ALLOW = "core.app.app_manager,apps._lib"
_EXCLUDE_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    ".pytest_cache", ".mypy_cache", ".tox", "dist", "build",
}
_MAGIC = ("*", "?", "[")
_MAX_FILE_BYTES = 512 * 1024
_MAX_TOTAL_BYTES = 8 * 1024 * 1024
_MAX_FILES_CAP = 300
_MAX_IMPORTS_CAP = 1000
_MAX_VIOLATIONS_CAP = 100
_MAX_CYCLES_CAP = 50
_MAX_CHARS_CAP = 1000
_MAX_DFS_DEPTH = 64
_INTERFACE_LINES = 50
_INTERFACE_CHARS = 4_000
_EMPTY_HINT = (
    'Not executed yet. Execute with {"paths":"*.py,apps/**/*.py,core/**/*.py"}.'
)

try:  # pragma: no cover - stdlib_module_names is 3.10+
    _STDLIB = set(sys.stdlib_module_names)
except AttributeError:  # pragma: no cover
    _STDLIB = set(getattr(sys, "builtin_module_names", ()))


# --------------------------------------------------------------------------- #
# small coercion helpers
# --------------------------------------------------------------------------- #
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
    """Split a glob pattern into a non-glob anchor dir and a relative glob."""
    is_abs = pattern.startswith("/")
    parts = [p for p in pattern.replace("\\", "/").split("/") if p != ""]
    magic_at = len(parts)
    for i, part in enumerate(parts):
        if _has_magic(part):
            magic_at = i
            break
    anchor_parts = parts[:magic_at]
    rel = "/".join(parts[magic_at:])
    anchor = "/".join(anchor_parts) or "."
    if is_abs:
        anchor = "/" + anchor
    return anchor, rel


# --------------------------------------------------------------------------- #
# guarded file discovery + reading
# --------------------------------------------------------------------------- #
def _collect_paths(raw, base: str, issues: list) -> list[str]:
    """Resolve comma-separated paths/globs to guarded .py files.

    Path-guard denials raise (caller converts to a clean success=False error).
    Missing glob bases / files become issue rows.
    """
    patterns = _split_names(raw if raw is not None and str(raw).strip() else _DEFAULT_PATHS)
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

    for pat in patterns:
        candidate = pat if os.path.isabs(pat) else os.path.join(base, pat)
        if _has_magic(candidate):
            anchor, rel = _glob_anchor(candidate)
            try:
                root = resolve_fs_path(anchor, default=base, must_exist=True,
                                       expect="dir")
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
                resolved = resolve_fs_path(candidate, default=base, must_exist=False)
            except Exception as exc:
                # A path-guard denial is a hard failure, not a silent skip.
                from apps._lib.path_guard import PathAccessError

                if isinstance(exc, PathAccessError):
                    raise
                issues.append({"file": pat, "reason": _clean_str(str(exc), 200)})
                continue
            if os.path.isdir(resolved):
                for dirpath, dirnames, filenames in os.walk(
                        resolved, topdown=True, followlinks=False):
                    dirnames[:] = sorted(
                        (d for d in dirnames if d not in _EXCLUDE_DIRS), key=str.lower)
                    for name in sorted(filenames, key=str.lower):
                        if fnmatch.fnmatch(name, "*.py"):
                            add(os.path.join(dirpath, name), resolved)
            elif os.path.isfile(resolved):
                add(resolved, os.path.dirname(resolved) or resolved)
            else:
                issues.append({"file": pat, "reason": "path not found"})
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


def _module_name(fp: str, base: str) -> str:
    """Dotted module name for a file relative to the working root."""
    rel = os.path.relpath(fp, base)
    if rel.startswith(".."):
        rel = os.path.basename(fp)
    rel = rel.replace(os.sep, "/")
    if rel.endswith(".py"):
        rel = rel[:-3]
    parts = [p for p in rel.split("/") if p and p != "."]
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _display_path(fp: str, base: str) -> str:
    rel = os.path.relpath(fp, base)
    return rel if not rel.startswith("..") else os.path.basename(fp)


# --------------------------------------------------------------------------- #
# policy + cycles
# --------------------------------------------------------------------------- #
def _under_prefix(module: str, prefixes: list[str]) -> bool:
    return any(module == p or module.startswith(p + ".") for p in prefixes)


def _is_allowed(module: str, allow: list[str]) -> bool:
    return _under_prefix(module, allow)


def _classify(importer: str, module: str, app_roots: list[str],
              allow: list[str]) -> Optional[str]:
    """Return a violation rule name, or None when the import is legal."""
    if _is_allowed(module, allow):
        return None
    top = module.split(".")[0]
    if top in _STDLIB:
        return None
    if _under_prefix(importer, app_roots) and _under_prefix(module, app_roots):
        return "app_to_app"
    if _under_prefix(importer, ["core"]) and _under_prefix(module, app_roots):
        return "core_to_apps"
    if _under_prefix(importer, app_roots) and _under_prefix(module, ["core"]):
        return "apps_core_internal"
    return None


_RULE_REASON = {
    "app_to_app": "app imports another app; breaks the single-writer model",
    "core_to_apps": "core must not depend on apps",
    "apps_core_internal": "apps may import only core.app.app_manager, not core internals",
}


def _find_cycles(adj: dict, nodes: set, max_cycles: int, max_chars: int):
    """Iterative-DFS cycle detection. Returns (cycles, truncated)."""
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {n: WHITE for n in nodes}
    cycles: list[dict] = []
    seen: set = set()

    for start in sorted(nodes):
        if color.get(start, WHITE) != WHITE:
            continue
        color[start] = GRAY
        path = [start]
        stack = [(start, iter(sorted(adj.get(start, ()))))]
        depth = 0
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                color[node] = BLACK
                stack.pop()
                path.pop()
                depth -= 1
                continue
            if nxt not in color:
                continue
            c = color.get(nxt, WHITE)
            if c == GRAY:
                idx = path.index(nxt) if nxt in path else 0
                cyc = path[idx:] + [nxt]
                key = tuple(sorted(set(cyc)))
                if key not in seen:
                    seen.add(key)
                    members = cyc[:-1]
                    reason = " -> ".join(members + [nxt])
                    reason, _, _ = truncate_text(reason, max_chars=max_chars, marker="...")
                    cycles.append({
                        "modules": members,
                        "edge_count": len(members),
                        "reason": reason,
                    })
                    if len(cycles) >= max_cycles:
                        return cycles, True
            elif c == WHITE and depth < _MAX_DFS_DEPTH:
                color[nxt] = GRAY
                path.append(nxt)
                stack.append((nxt, iter(sorted(adj.get(nxt, ())))))
                depth += 1
        if len(cycles) >= max_cycles:
            return cycles, True
    return cycles, False


def _fail(error: str) -> dict:
    return {
        "success": False,
        "files_parsed": 0, "import_count": 0, "violation_count": 0,
        "cycle_count": 0, "clean": False,
        "violations": [], "cycles": [], "issues": [], "focus_hint": {},
        "truncated": False, "error": error,
        "past_action_summary": f"dep_guard failed: {error}",
    }


# --------------------------------------------------------------------------- #
# core execution
# --------------------------------------------------------------------------- #
def execute_dep_guard(params: dict, cfg: dict,
                      handler: Optional[AppHandler] = None) -> dict:
    max_files = _coerce_int(
        params.get("max_files", cfg.get("max_files", 120)), 120, 1, _MAX_FILES_CAP)
    max_imports = _coerce_int(
        params.get("max_imports", cfg.get("max_imports", 400)), 400, 1, _MAX_IMPORTS_CAP)
    max_violations = _coerce_int(
        params.get("max_violations", cfg.get("max_violations", 30)), 30, 1, _MAX_VIOLATIONS_CAP)
    max_cycles = _coerce_int(
        params.get("max_cycles", cfg.get("max_cycles", 12)), 12, 1, _MAX_CYCLES_CAP)
    max_chars = _coerce_int(
        params.get("max_chars", cfg.get("max_chars", 200)), 200, 1, _MAX_CHARS_CAP)
    app_roots = _split_names(
        params.get("app_roots", cfg.get("app_roots", _DEFAULT_APP_ROOTS))) or [_DEFAULT_APP_ROOTS]
    allow = _split_names(
        params.get("allow_imports", cfg.get("allow_imports", _DEFAULT_ALLOW))) or [_DEFAULT_ALLOW]
    include_stdlib = _as_bool(
        params.get("include_stdlib", cfg.get("include_stdlib", False)), False)
    base = str(params.get("working_dir") or cfg.get("working_dir") or ".").strip() or "."

    issues: list = []
    try:
        files = _collect_paths(params.get("paths"), base, issues)
    except Exception as exc:  # path-guard denial -> clean failure
        out = path_error_result(exc, "")
        out.update(_fail(out.get("error", str(exc))))
        out["success"] = False
        return out

    truncated = False
    if len(files) > max_files:
        truncated = True
    files = files[:max_files]
    if not files:
        out = _fail("no Python files found (check paths / working_dir)")
        out["issues"] = issues[:max_violations]
        return out

    # parse (never import/execute) every guarded file
    parsed: list[tuple[str, str, object]] = []
    module_file: dict[str, str] = {}
    total_bytes = 0
    for fp in files:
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
            tree = ast.parse(text)
        except SyntaxError as exc:
            issues.append({
                "file": os.path.basename(fp),
                "reason": _clean_str(f"syntax error line {exc.lineno}: {exc.msg}", max_chars),
            })
            continue
        rel = _display_path(fp, base)
        module = _module_name(fp, base)
        parsed.append((rel, module, tree))
        module_file.setdefault(module, rel)

    # collect imports from every parsed AST
    imports: list[dict] = []
    for rel, module, tree in parsed:
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.append({
                        "file": rel, "line": node.lineno,
                        "module": module, "target": alias.name,
                    })
            elif isinstance(node, ast.ImportFrom):
                if node.level and node.level > 0:
                    issues.append({
                        "file": rel,
                        "reason": _clean_str(
                            f"relative_import_skipped (level {node.level}): {node.module or ''}",
                            max_chars),
                    })
                    continue
                if node.module:
                    imports.append({
                        "file": rel, "line": node.lineno,
                        "module": module, "target": node.module,
                    })

    if len(imports) > max_imports:
        truncated = True
    imports = imports[:max_imports]

    violations: list[dict] = []
    adj: dict[str, set] = {}
    nodes: set[str] = set(module_file)
    import_count = 0
    for imp in imports:
        target = imp["target"]
        if not target:
            continue
        top = target.split(".")[0]
        if top in _STDLIB and not include_stdlib:
            continue  # allowed and not counted by default
        import_count += 1
        rule = _classify(imp["module"], target, app_roots, allow)
        if rule:
            if len(violations) < max_violations:
                violations.append({
                    "file": imp["file"], "line": imp["line"],
                    "module": target, "rule": rule,
                    "reason": _clean_str(_RULE_REASON.get(rule, rule), max_chars),
                })
            elif len(violations) == max_violations:
                truncated = True
        # in-scope graph edge: target is scanned or an app/core-prefixed module
        if target in module_file or top in app_roots or top == "core":
            adj.setdefault(imp["module"], set()).add(target)
            nodes.add(imp["module"])
            nodes.add(target)

    cycles, cycle_trunc = _find_cycles(adj, nodes, max_cycles, max_chars)
    truncated = truncated or cycle_trunc
    if len(cycles) > max_cycles:
        truncated = True
        cycles = cycles[:max_cycles]
    if len(issues) > max_violations:
        truncated = True

    clean = not violations and not cycles

    # ready-to-paste read_from_file focus hint
    focus_hint: dict = {}
    if violations:
        first = violations[0]
        focus_hint = {"file": first["file"], "line": first["line"]}
    elif cycles:
        members = cycles[0].get("modules") or []
        first_mod = members[0] if members else ""
        if first_mod in module_file:
            focus_hint = {"file": module_file[first_mod], "line": 1}

    result = {
        "success": True,
        "files_parsed": len(parsed),
        "import_count": import_count,
        "violation_count": len(violations),
        "cycle_count": len(cycles),
        "clean": clean,
        "violations": violations[:max_violations],
        "cycles": cycles[:max_cycles],
        "issues": issues[:max_violations],
        "focus_hint": focus_hint,
        "truncated": truncated,
        "past_action_summary": (
            f"dep_guard: violations={len(violations)} cycles={len(cycles)} "
            f"clean={'y' if clean else 'n'} files={len(parsed)}"
            + (" (truncated)" if truncated else "")
        ),
    }
    return result


# --------------------------------------------------------------------------- #
# interface + handler
# --------------------------------------------------------------------------- #
def generate_dep_guard_interface(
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
            f"  Files: {res.get('files_parsed', 0)}  Imports: {res.get('import_count', 0)}  "
            f"Violations: {res.get('violation_count', 0)}  Cycles: {res.get('cycle_count', 0)}  "
            f"Clean: {'y' if res.get('clean') else 'n'}",
        ]
        rows: list[str] = []
        for r in res.get("violations", []):
            rows.append(
                f"violation: {r.get('file', '')}:{r.get('line', '')} "
                f"{r.get('module', '')} -> {r.get('rule', '')}")
        for r in res.get("cycles", []):
            rows.append(f"cycle: {r.get('reason', '')}")
        for r in res.get("issues", []):
            rows.append(f"issue: {r.get('file', '')} {r.get('reason', '')}")
        if rows:
            preview, pre_trunc, _, _ = truncate_lines(
                "\n".join(rows), max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS,
            )
            lines.append("")
            lines.extend("  " + line for line in preview.splitlines())
            if pre_trunc:
                lines.append("  ... (rows truncated)")
        fh = res.get("focus_hint") or {}
        if fh:
            lines.append(f"  Focus: {fh.get('file', '')}:{fh.get('line', '')}")
        if res.get("truncated"):
            lines.append("  (capped: files/imports/rows/chars)")
        return lines

    return build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT,
    )


class DepGuardHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_dep_guard_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_dep_guard(params, cfg, self)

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
            return f"dep_guard failed: {result.get('error', 'unknown error')}"
        return (
            f"dep_guard: violations={result.get('violation_count', 0)} "
            f"cycles={result.get('cycle_count', 0)} "
            f"clean={'y' if result.get('clean') else 'n'} "
            f"files={result.get('files_parsed', 0)}"
        )
