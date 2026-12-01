"""change_impact — read-only AST pre-edit blast-radius briefing.

Parses path-guarded working-dir Python files with ``ast`` (parse only, never
imports or executes them), locates a target symbol/module and its current
signature, then emits capped caller/reference, importer and test rows, a
``high|medium|low`` risk verdict, a ready-to-paste ``call_site_audit`` sketch
carrying the CURRENT signature and a ``read_from_file`` focus hint. Stateless:
the last briefing is echoed into this app's own tab via ``_update_tabs``.
No subprocess, shell, writes or network; only core.app.app_manager.AppHandler
and apps._lib.* are imported.
"""
from __future__ import annotations

import ast
import fnmatch
import glob
import json
import os
import re
from typing import Optional

from apps._lib.interface import build_interface, tab_result, action_summary
from apps._lib.output import truncate_lines, truncate_text, mark_truncated, preview_lines
from apps._lib.path_guard import (PathAccessError, path_error_result, resolve_fs_path,
                                  service_path_error)
from core.app.app_manager import AppHandler

_APP_ID = "change_impact"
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
_MAX_REFS_CAP = 100
_MAX_IMPORTERS_CAP = 100
_MAX_TESTS_CAP = 100
_MAX_CHARS_CAP = 1000
_INTERFACE_LINES = 50
_INTERFACE_CHARS = 4_000
_AUDIT_HINT_CHARS = 240
_RE_SYMBOL = re.compile(r"^[A-Za-z_]\w*$")
_RE_MODULE = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$")
_EMPTY_HINT = (
    'Not executed yet. Execute with {"target": "process_order", '
    '"paths": "apps/**/*.py,core/**/*.py"}.'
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
    out, _, _ = truncate_text(str(value).strip(), max_chars=max_chars, marker="")
    return out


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


from apps._lib.params import str_list as _str_list
from apps._lib.results import failure_result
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
    return failure_result("change_impact", error,
                          defaults={"target": "", "files_parsed": 0, "definition": {}, "ref_count": 0, "importer_count": 0, "test_count": 0, "risk": "low", "risk_reason": "", "refs": [], "importers": [], "tests": [], "audit_params": {}, "focus_hint": {}},
                          summary=f"change_impact failed: {error}")


def _is_test_file(rel: str) -> bool:
    parts = rel.replace("\\", "/").split("/")
    name = parts[-1]
    if name.startswith("test_") or name.endswith("_test.py"):
        return True
    return "tests" in parts[:-1]


def _dotted_module(rel: str) -> str:
    parts = rel.replace("\\", "/").split("/")
    if parts and parts[-1].endswith(".py"):
        parts[-1] = parts[-1][:-3]
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(p for p in parts if p)


def _read_source(fp: str, byte_cap: int) -> tuple[Optional[str], bool, bool]:
    """Return (utf-8 text or None, binary_skip, oversized)."""
    # Issue #534: deny service-owned/credential paths before any byte read.
    if service_path_error(os.path.realpath(fp)):
        return None, True, False
    try:
        if os.path.getsize(fp) > byte_cap:
            return None, False, True
        with open(fp, "rb") as fh:
            data = fh.read(byte_cap + 1)
    except OSError:
        return None, False, False
    if len(data) > byte_cap:
        return None, False, True
    if b"\0" in data[:8192]:
        return None, True, False
    return data.decode("utf-8", errors="replace"), False, False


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


def _sig_descriptor(node) -> dict:
    """Current signature as call_site_audit-ready counts + keyword names."""
    a = node.args
    all_pos = list(getattr(a, "posonlyargs", [])) + list(a.args)
    defaults = list(a.defaults)
    required_pos = len(all_pos) - len(defaults)
    kwonly = [arg.arg for arg in a.kwonlyargs]
    required_kwonly = [
        arg.arg for arg, d in zip(a.kwonlyargs, a.kw_defaults) if d is None
    ]
    return {
        "required_pos": required_pos,
        "optional_pos": len(defaults),
        "keywords": kwonly,
        "required_keywords": required_kwonly,
    }


def _collect_files(raw, cfg: dict, base: str, file_glob: str,
                   include_tests: bool, issues: list, max_files: int,
                   extra_exclude=None):
    """Resolve comma-separated paths/globs to a capped list of guarded .py files.

    Returns (files, truncated). Path-guard denials raise PathAccessError for the
    caller to convert into a clean success=False error.
    """
    patterns = _str_list(raw) or ["."]
    # Issue #369: honor the per-call `exclude_dirs` param alongside admin cfg.
    excluded = (set(_DEFAULT_EXCLUDE_DIRS) | set(_str_list(cfg.get("exclude_dirs")))
                | set(_str_list(extra_exclude)))
    files: list[str] = []
    seen: set[str] = set()
    truncated = False

    def add(fp: str) -> None:
        nonlocal truncated
        if not os.path.isfile(fp):
            return
        if not fnmatch.fnmatchcase(os.path.basename(fp), file_glob):
            return
        real = os.path.realpath(fp)
        if real in seen:
            return
        if not _within(real, base):
            return
        if not include_tests and _is_test_file(os.path.relpath(fp, base)):
            return
        if len(files) >= max_files:
            truncated = True
            return
        try:
            resolved = resolve_fs_path(fp, app_config=cfg, expect="file", must_exist=True)
        except Exception as exc:
            issues.append({"file": os.path.basename(fp),
                           "reason": _clean_str(str(exc), 200)})
            return
        # Issue #534: deny service-owned/credential paths for collected files.
        _denied = service_path_error(resolved)
        if _denied:
            issues.append({"file": os.path.basename(fp),
                           "reason": _clean_str(_denied, 200)})
            return
        seen.add(resolved)
        files.append(resolved)

    for pat in patterns:
        if truncated:
            break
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
                    add(fp)
                    if truncated:
                        break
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
                        add(os.path.join(dirpath, name))
                        if truncated:
                            break
            elif os.path.isfile(resolved):
                add(resolved)
            else:
                issues.append({"file": pat, "reason": "path not found"})
    return files, truncated


def _find_definition(parsed, target: str, kind: str, base: str,
                     max_chars: int):
    """Return an internal definition record or None."""
    if kind == "module":
        for rel, abs_path, tree, _is_test in parsed:
            dotted = _dotted_module(rel)
            if dotted == target or dotted.endswith("." + target):
                return {
                    "file": rel, "line": 1, "kind": "module", "signature": "",
                    "_abs": abs_path, "_module": dotted, "_node": None,
                }
        return None

    # symbol: prefer top-level defs, then fall back to nested ones.
    for rel, abs_path, tree, _is_test in parsed:
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                    and node.name == target:
                return {
                    "file": rel, "line": getattr(node, "lineno", 0),
                    "kind": "class" if isinstance(node, ast.ClassDef) else "function",
                    "signature": _signature(node, max_chars),
                    "_abs": abs_path, "_module": _dotted_module(rel), "_node": node,
                }
    for rel, abs_path, tree, _is_test in parsed:
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                    and node.name == target:
                return {
                    "file": rel, "line": getattr(node, "lineno", 0),
                    "kind": "class" if isinstance(node, ast.ClassDef) else "function",
                    "signature": _signature(node, max_chars),
                    "_abs": abs_path, "_module": _dotted_module(rel), "_node": node,
                }
    return None


def _collect_refs(parsed, target: str, max_chars: int):
    """Capped [{file, line, kind, snippet}] rows for calls/name-loads of target."""
    rows: list[dict] = []
    call_func_ids: set[int] = set()
    for rel, abs_path, tree, is_test in parsed:
        source_lines = getattr(tree, "_source_lines", [])
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                f = node.func
                matched = ((isinstance(f, ast.Name) and f.id == target)
                           or (isinstance(f, ast.Attribute) and f.attr == target))
                if matched:
                    call_func_ids.add(id(f))
                    lineno = getattr(node, "lineno", 0)
                    snippet = source_lines[lineno - 1] if 1 <= lineno <= len(source_lines) else ""
                    rows.append({
                        "file": rel, "line": lineno, "kind": "call",
                        "snippet": _clean_str(snippet, max_chars),
                        "_abs": abs_path, "_test": is_test,
                    })
            elif (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
                  and node.id == target and id(node) not in call_func_ids):
                lineno = getattr(node, "lineno", 0)
                snippet = source_lines[lineno - 1] if 1 <= lineno <= len(source_lines) else ""
                rows.append({
                    "file": rel, "line": lineno, "kind": "reference",
                    "snippet": _clean_str(snippet, max_chars),
                    "_abs": abs_path, "_test": is_test,
                })
    rows.sort(key=lambda r: (r["file"], r["line"], r["kind"]))
    return rows


def _collect_importers(parsed, module: str, symbol: str, kind: str, max_chars: int):
    """Capped [{file, module, line}] rows for modules importing the target.

    For ``kind=module`` any import of that module (or a submodule) counts.
    For ``kind=symbol`` only ``from <module> import <symbol>`` counts, so an
    unrelated symbol shared by the same module is not reported as an importer.
    """
    rows: list[dict] = []
    seen: set[tuple] = set()
    if not module:
        return rows
    for rel, abs_path, tree, _is_test in parsed:
        for node in ast.walk(tree):
            name = ""
            if isinstance(node, ast.Import):
                if kind == "module":
                    for alias in node.names:
                        if alias.name == module or alias.name.startswith(module + "."):
                            name = alias.name
                            break
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if not (mod == module or mod.startswith(module + ".")):
                    continue
                if kind == "symbol":
                    if any(alias.name == symbol for alias in node.names):
                        name = mod
                else:
                    name = mod
            if not name:
                continue
            key = (rel, getattr(node, "lineno", 0), name)
            if key in seen:
                continue
            seen.add(key)
            rows.append({
                "file": rel, "module": _clean_str(name, max_chars),
                "line": getattr(node, "lineno", 0), "_abs": abs_path,
            })
    rows.sort(key=lambda r: (r["file"], r["line"]))
    return rows


def _risk(call_count: int, ref_count: int, importer_count: int,
          test_count: int) -> tuple[str, str]:
    if ref_count >= 3 or importer_count >= 2 or (test_count > 0 and call_count > 0):
        return "high", (
            f"refs={ref_count}, importers={importer_count}, tests={test_count} "
            "(widely referenced or imported)"
        )
    if ref_count or importer_count or test_count:
        return "medium", (
            f"refs={ref_count}, importers={importer_count}, tests={test_count} "
            "(some references exist)"
        )
    return "low", "no references, importers or tests found"


def execute_change_impact(params: dict, cfg: dict,
                          handler: Optional[AppHandler] = None) -> dict:
    max_files = _coerce_int(
        params.get("max_files", cfg.get("max_files", 100)), 100, 1, _MAX_FILES_CAP)
    max_refs = _coerce_int(
        params.get("max_refs", cfg.get("max_refs", 40)), 40, 1, _MAX_REFS_CAP)
    max_importers = _coerce_int(
        params.get("max_importers", cfg.get("max_importers", 30)), 30, 1, _MAX_IMPORTERS_CAP)
    max_tests = _coerce_int(
        params.get("max_tests", cfg.get("max_tests", 30)), 30, 1, _MAX_TESTS_CAP)
    max_chars = _coerce_int(
        params.get("max_chars", cfg.get("max_chars", 220)), 220, 1, _MAX_CHARS_CAP)
    include_tests = _as_bool(
        params.get("include_tests", cfg.get("include_tests", True)), True)

    target = str(params.get("target") or "").strip()
    kind = str(params.get("kind") or "symbol").strip().lower()
    if kind not in ("symbol", "module"):
        kind = "symbol"
    if not target:
        return _fail("target must be a non-empty symbol or module name")
    if kind == "symbol" and not _RE_SYMBOL.match(target):
        return _fail("target must be a valid identifier (e.g. 'process_order')")
    if kind == "module" and not _RE_MODULE.match(target):
        return _fail("target must be a valid dotted module path (e.g. 'apps.order')")

    file_glob = str(params.get("file_glob") or "*.py").strip() or "*.py"
    wd = str(params.get("working_dir") or cfg.get("working_dir", ".") or ".").strip() or "."
    try:
        base = resolve_fs_path(wd, app_config=cfg, default=".", must_exist=True, expect="dir")
    except Exception as e:
        return path_error_result(e, wd)

    issues: list = []
    try:
        files, truncated = _collect_files(
            params.get("paths"), cfg, base, file_glob, include_tests, issues, max_files,
            extra_exclude=params.get("exclude_dirs"))
    except Exception as exc:  # path-guard denial -> clean failure
        out = path_error_result(exc, params.get("paths", ""))
        out.update(_fail(out.get("error", str(exc))))
        out["success"] = False
        return out
    if not files:
        out = _fail("no Python files found to scan (check paths / file_glob / working_dir)")
        out["issues"] = issues[:10]
        return out

    total_bytes = 0
    parsed = []
    for fp in files:
        rel = os.path.relpath(fp, base) if _within(fp, base) else os.path.basename(fp)
        text, bin_skip, oversized = _read_source(fp, _MAX_FILE_BYTES)
        if oversized:
            truncated = True
            issues.append({"file": rel, "reason": "oversized file skipped"})
            continue
        if bin_skip or text is None:
            issues.append({"file": rel, "reason": "binary/unreadable file skipped"})
            continue
        total_bytes += len(text)
        if total_bytes > _MAX_TOTAL_BYTES:
            truncated = True
            break
        try:
            tree = ast.parse(text)  # parse only — never import/execute
        except (SyntaxError, ValueError) as exc:
            issues.append({"file": rel, "reason": _clean_str(
                f"syntax error: {getattr(exc, 'msg', exc)}", max_chars)})
            continue
        tree._source_lines = text.splitlines()  # type: ignore[attr-defined]
        parsed.append((rel, fp, tree, _is_test_file(rel)))

    definition = _find_definition(parsed, target, kind, base, max_chars)
    all_refs = _collect_refs(parsed, target, max_chars)
    call_count = sum(1 for r in all_refs if r["kind"] == "call")
    module = definition["_module"] if definition else (target if kind == "module" else "")
    all_importers = _collect_importers(parsed, module, target, kind, max_chars)
    all_tests = [
        {"file": r["file"], "line": r["line"], "name": _clean_str(r["snippet"], max_chars)}
        for r in all_refs if r["_test"]
    ]

    if len(all_refs) > max_refs or len(all_importers) > max_importers \
            or len(all_tests) > max_tests:
        truncated = True
    refs = all_refs[:max_refs]
    importers = all_importers[:max_importers]
    tests = all_tests[:max_tests]

    risk, risk_reason = _risk(call_count, len(all_refs), len(all_importers), len(all_tests))

    if definition is not None:
        descriptor = _sig_descriptor(definition["_node"]) if definition["_node"] else {
            "required_pos": 0, "optional_pos": 0, "keywords": [], "required_keywords": [],
        }
        audit_params = {
            "func": target,
            "required_pos": descriptor["required_pos"],
            "optional_pos": descriptor["optional_pos"],
            "keywords": descriptor["keywords"],
            "required_keywords": descriptor["required_keywords"],
            "module": definition["_module"],
        }
        focus_hint = {
            "filePath": definition["_abs"],
            "file": definition["file"],
            "line": definition["line"],
        }
        public_definition = {
            "file": definition["file"], "line": definition["line"],
            "kind": definition["kind"], "signature": definition["signature"],
        }
    else:
        audit_params = {}
        focus_hint = {}
        public_definition = {}

    for rows in (refs, importers):
        for row in rows:
            row.pop("_abs", None)
    for row in refs:
        row.pop("_test", None)

    return {
        "success": True,
        "target": target,
        "files_parsed": len(parsed),
        "definition": public_definition,
        "ref_count": len(all_refs),
        "importer_count": len(all_importers),
        "test_count": len(all_tests),
        "risk": risk,
        "risk_reason": risk_reason,
        "refs": refs,
        "importers": importers,
        "tests": tests,
        "audit_params": audit_params,
        "focus_hint": focus_hint,
        "truncated": truncated,
        "call_count": call_count,
        "issues": issues[:10],
        "past_action_summary": mark_truncated(
            f"change_impact: target={target} risk={risk} refs={len(all_refs)} "
            f"importers={len(all_importers)} tests={len(all_tests)} "
            f"files={len(parsed)}", truncated
        ),
    }


def generate_change_impact_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    # An explicit impact_state param wins so a human can seed/transplant state.
    explicit = params.get("impact_state")
    if isinstance(explicit, dict):
        result = explicit
    elif result is None:
        result = tab_result(params)

    target = params.get("target") or (result or {}).get("target", "")
    request_lines: list[str] = []
    if target:
        capped_target, _, _ = truncate_text(str(target), max_chars=200, marker="...")
        request_lines.append(f"  Target: {capped_target}")
    if params.get("paths") or (result or {}).get("paths"):
        raw_paths = params.get('paths') or (result or {}).get('paths')
        capped_paths, _, _ = truncate_text(str(raw_paths), max_chars=200, marker="...")
        request_lines.append(f"  Paths: {capped_paths}")

    def success_lines(res: dict):
        lines = [
            f"  Risk: {res.get('risk', 'low')}  Refs: {res.get('ref_count', 0)}  "
            f"Importers: {res.get('importer_count', 0)}  Tests: {res.get('test_count', 0)}"
        ]
        definition = res.get("definition") or {}
        if definition:
            lines.append(
                f"  Definition: {definition.get('file', '')}:{definition.get('line', 0)} "
                f"[{definition.get('kind', '')}] {definition.get('signature', '')}"
            )
        rows = []
        for i, r in enumerate((res.get("refs", []) or [])[:50], 1):  # Issue #547
            rows.append(
                f"{i}. {r.get('file', '')}:{r.get('line', 0)} [{r.get('kind', '')}] "
                f"— {r.get('snippet', '')}"
            )
        for imp in (res.get("importers", []) or [])[:50]:  # Issue #547
            rows.append(f"import: {imp.get('file', '')}:{imp.get('line', 0)} "
                        f"-> {imp.get('module', '')}")
        for t in (res.get("tests", []) or [])[:50]:  # Issue #547
            rows.append(f"test: {t.get('file', '')}:{t.get('line', 0)} {t.get('name', '')}")
        if rows:
            lines.extend(preview_lines(rows, max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS,
                         blank=True, marker="  ... (rows truncated)"))
        else:
            lines.append("  (no references found)")
        ap = res.get("audit_params") or {}
        if ap:
            hint, _, _ = truncate_text(
                json.dumps(ap, ensure_ascii=False, separators=(",", ":")),
                max_chars=_AUDIT_HINT_CHARS, marker="...",
            )
            lines.append(f"  Audit: {hint}")
        fh = res.get("focus_hint") or {}
        if fh:
            hint, _, _ = truncate_text(
                json.dumps(fh, ensure_ascii=False, separators=(",", ":")),
                max_chars=200, marker="...",
            )
            lines.append(f"  Focus: {hint}")
        if res.get("truncated"):
            lines.append("  (capped: files/rows/chars)")
        return lines

    rendered = build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT,
    )
    # Issue #295: final backstop so no other field can bypass the per-field caps.
    out, _, _, _ = truncate_lines(rendered, max_lines=50, max_chars=8000)
    return out


class ChangeImpactHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_change_impact_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_change_impact(params, cfg, self)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            stored["target"] = result.get("target", params.get("target", ""))
            stored["paths"] = params.get("paths", "")
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "target": params.get("target", ""),
                    "paths": params.get("paths", ""),
                    "agent_id": params.get("agent_id", ""),
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return action_summary(result, "change_impact", (
            f"change_impact: target={result.get('target', '')} "
            f"risk={result.get('risk', 'low')} refs={result.get('ref_count', 0)} "
            f"importers={result.get('importer_count', 0)} tests={result.get('test_count', 0)}"
        ))
