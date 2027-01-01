"""Read-only AST call-site auditor.

Given a target function name and its new signature, parse path-guarded
working-dir Python files with `ast` (parse only, never execute), classify each
call against the signature, and emit capped findings + a `safe` flag + a
ready-to-paste `read_from_file` hint. No subprocess, shell, writes or network;
only core.app.app_manager.AppHandler and apps._lib.* are imported.
"""
from __future__ import annotations

import ast
import fnmatch
import json
import os
import re
from typing import Optional

from apps._lib.interface import build_interface, tab_result, action_summary
from apps._lib.output import truncate_lines, truncate_text, mark_truncated, preview_lines
from apps._lib.path_guard import (PathAccessError, path_error_result, resolve_fs_path,
                                  service_path_error)
from core.app.app_manager import AppHandler

_APP_ID = "call_site_audit"
_MAX_FILES = 200
_MAX_FINDINGS = 200
_MAX_CHARS = 1000
_MAX_FILE_BYTES = 512 * 1024
_BINARY_SNIFF_BYTES = 8192
_INTERFACE_MAX_LINES = 48
_INTERFACE_MAX_CHARS = 4_000
_MAX_UNSAFE_FILES = 12

# #221: local stand-in for gate-owned apps/_lib/scan.py::collect_source_paths.
# This app's narrower default (no dist/build) is kept until gate supplies the
# shared walker with a per-app exclude argument (see proposals/_lib-requests.md).
_DEFAULT_EXCLUDE_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    ".pytest_cache", ".mypy_cache", ".tox",
}

_RE_FUNC = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$")
_UNSAFE_STATUSES = {"too_many_positional", "missing_required", "unknown_keyword"}


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


from apps._lib.params import str_list as _str_list
from apps._lib.results import failure_result
def _name_set(value) -> set[str]:
    if isinstance(value, dict):
        return _str_list(list(value.keys()))
    return set(_str_list(value))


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


def _clean(value, max_chars: int) -> str:
    out, _, _ = truncate_text(str(value).strip(), max_chars=max_chars, marker="")
    return out


def _within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except Exception:
        return False


def _fail(error: str) -> dict:
    return failure_result("call_site_audit", error,
                          defaults={"op": "audit", "func": "", "safe": False, "scanned_files": 0, "call_count": 0, "ok_count": 0, "unsafe_count": 0, "findings": [], "unsafe_files": [], "focus_hint": ""},
                          summary=f"call_site_audit failed: {error}")


def _attr_base(node) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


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
    if b"\0" in data[:_BINARY_SNIFF_BYTES]:
        return None, True, False
    return data.decode("utf-8", errors="replace"), False, False


def _command_hint(*commands, max_chars):
    # Local stand-in until gate lands apps._lib.hints.command_hint (issue #132).
    # Each command is (app_id, params_dict); JSON-dump with ensure_ascii=False,
    # join with " | ", cap the raw string via truncate_text(marker="").
    hint = " | ".join(
        app_id + " " + json.dumps(params, ensure_ascii=False)
        for app_id, params in commands
    )
    capped, _, _ = truncate_text(hint, max_chars=max_chars, marker="")
    return capped


def _focus_hint(abs_path: str, max_chars: int) -> str:
    return _command_hint(
        ("read_from_file", {"filePath": abs_path, "max_chars": 2000}),
        max_chars=max_chars,
    )


def _collect_files(targets: list[str], base: str, file_glob: str,
                   exclude_dirs: set[str], max_files: int, cfg: dict) -> tuple[list[str], bool]:
    """Resolve targets into a capped list of real Python files."""
    files: list[str] = []
    seen: set[str] = set()
    truncated = False

    def _add(fp: str) -> None:
        nonlocal truncated
        real = os.path.realpath(fp)
        if real in seen:
            return
        # Re-validate each collected file against the path guard (symlink safety).
        try:
            resolved = resolve_fs_path(fp, app_config=cfg, expect="file", must_exist=True)
        except Exception:
            return
        # Issue #534: deny service-owned/credential paths for collected files.
        if service_path_error(resolved):
            return
        if resolved in seen:
            return
        if len(files) >= max_files:
            truncated = True
            return
        seen.add(resolved)
        files.append(resolved)

    for target in targets:
        if truncated:
            break
        if os.path.isfile(target):
            if fnmatch.fnmatchcase(os.path.basename(target), file_glob):
                _add(target)
        elif os.path.isdir(target):
            for dirpath, dirnames, filenames in os.walk(target, topdown=True, followlinks=False):
                if truncated:
                    break
                dirnames[:] = sorted((d for d in dirnames if d not in exclude_dirs), key=str.lower)
                for name in sorted(filenames, key=str.lower):
                    if not fnmatch.fnmatchcase(name, file_glob):
                        continue
                    _add(os.path.join(dirpath, name))
                    if truncated:
                        break
    return files, truncated


def _classify(node: ast.Call, fname: str, module_last: str,
              required_pos: int, optional_pos: int, allowed: set[str],
              required_kw: set[str], max_chars: int,
              snippet: str, path: str, abs_path: str) -> dict:
    has_star = any(isinstance(a, ast.Starred) for a in node.args)
    has_dstar = any(kw.arg is None for kw in node.keywords)
    line = getattr(node, "lineno", 0)
    row = {"file": path, "line": line, "status": "ok", "reason": "", "snippet": snippet,
           "_abs": abs_path}
    if has_star or has_dstar:
        row["status"] = "unresolved"
        row["reason"] = "call uses *args/**kwargs expansion; arity not statically decidable"
        return row

    n_pos = len(node.args)
    kws = [kw.arg for kw in node.keywords if kw.arg]
    max_pos = required_pos + optional_pos
    if n_pos > max_pos:
        row["status"] = "too_many_positional"
        row["reason"] = f"{n_pos} positional args > max {max_pos} ({required_pos}+{optional_pos})"
    elif n_pos < required_pos or any(rk not in kws for rk in required_kw):
        row["status"] = "missing_required"
        bits = []
        if n_pos < required_pos:
            bits.append(f"only {n_pos} positional args, need {required_pos}")
        missing = [rk for rk in required_kw if rk not in kws]
        if missing:
            bits.append("missing required keyword(s): " + ", ".join(missing))
        row["reason"] = "; ".join(bits)
    else:
        unknown = [k for k in kws if k not in allowed]
        if unknown:
            row["status"] = "unknown_keyword"
            row["reason"] = "unknown keyword(s): " + ", ".join(unknown)
        else:
            row["reason"] = (
                f"call matches signature (pos={n_pos}/{required_pos}+{optional_pos}"
                + (f", kw={','.join(kws)}" if kws else "") + ")"
            )
    row["reason"] = _clean(row["reason"], max_chars)
    row["snippet"] = _clean(snippet, max_chars)
    return row


def execute_call_site_audit(params: dict, cfg: dict,
                            handler: Optional[AppHandler] = None) -> dict:
    max_findings = _coerce_int(params.get("max_findings", cfg.get("max_findings", 80)), 80, 1, _MAX_FINDINGS)
    max_files = _coerce_int(params.get("max_files", cfg.get("max_files", 80)), 80, 1, _MAX_FILES)
    max_chars = _coerce_int(params.get("max_chars", cfg.get("max_chars", 300)), 300, 1, _MAX_CHARS)

    op = str(params.get("op") or "audit").strip().lower()
    if op == "clear":
        return {
            "success": True, "op": "clear", "func": "", "safe": True,
            "scanned_files": 0, "call_count": 0, "ok_count": 0, "unsafe_count": 0,
            "findings": [], "unsafe_files": [], "focus_hint": "", "truncated": False,
            "past_action_summary": "call_site_audit: cleared",
        }
    if op != "audit":
        return _fail(f"unknown op: {op} (want audit|clear)")

    fname_raw = str(params.get("func") or "").strip()
    if not fname_raw or not _RE_FUNC.match(fname_raw):
        return _fail("func must be a non-empty identifier (e.g. 'process' or 'mod.process')")
    fname = fname_raw.split(".")[-1]
    module = str(params.get("module") or "").strip()
    module_last = module.split(".")[-1] if module else ""

    required_pos = _coerce_int(params.get("required_pos", 0), 0, 0, 32)
    optional_pos = _coerce_int(params.get("optional_pos", 0), 0, 0, 32)
    keywords = _str_list(params.get("keywords"))
    required_kw = _name_set(params.get("required_keywords"))
    allowed = set(keywords) | required_kw
    file_glob = str(params.get("file_glob") or "*.py").strip() or "*.py"
    excluded = _DEFAULT_EXCLUDE_DIRS | _name_set(params.get("exclude_dirs"))

    wd = str(params.get("working_dir") or cfg.get("working_dir", ".") or ".").strip() or "."
    try:
        base = resolve_fs_path(wd, app_config=cfg, default=".", must_exist=True, expect="dir")
    except Exception as e:
        return path_error_result(e, wd)

    paths_raw = str(params.get("paths") or "").strip()
    entries = [p.strip() for p in paths_raw.replace("\n", ",").split(",") if p.strip()]
    targets: list[str] = []
    if entries:
        for entry in entries:
            candidate = entry if os.path.isabs(entry) else os.path.join(base, entry)
            try:
                resolved = resolve_fs_path(candidate, app_config=cfg, must_exist=True)
            except Exception as e:
                return path_error_result(e, entry)
            # Issue #534: deny service-owned roots before scanning.
            _denied = service_path_error(resolved)
            if _denied:
                return path_error_result(PathAccessError(_denied), entry)
            targets.append(resolved)
    else:
        targets.append(base)

    files, capped = _collect_files(targets, base, file_glob, excluded, max_files, cfg)
    truncated = capped
    if not files:
        return _fail("no Python files found to scan (check paths/file_glob)")

    findings: list[dict] = []
    scanned = 0
    skipped_binary = 0
    skipped_syntax = 0
    for fp in files:
        text, bin_skip, oversized = _read_source(fp, _MAX_FILE_BYTES)
        if oversized:
            truncated = True
            continue
        if bin_skip or text is None:
            skipped_binary += 1
            continue
        try:
            tree = ast.parse(text)  # parse only — never execute scanned code
        except (SyntaxError, ValueError):
            skipped_syntax += 1
            continue
        scanned += 1
        source_lines = text.splitlines()
        rel = os.path.relpath(fp, base) if _within(fp, base) else os.path.basename(fp)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            matched = False
            if isinstance(f, ast.Name):
                matched = (f.id == fname)
            elif isinstance(f, ast.Attribute):
                matched = (f.attr == fname and (not module_last or _attr_base(f.value) == module_last))
            if not matched:
                continue
            lineno = getattr(node, "lineno", 0)
            snippet = source_lines[lineno - 1] if 1 <= lineno <= len(source_lines) else ""
            findings.append(_classify(
                node, fname, module_last, required_pos, optional_pos, allowed,
                required_kw, max_chars, snippet, rel, fp,
            ))

    unsafe = [f for f in findings if f["status"] in _UNSAFE_STATUSES]
    ok_count = sum(1 for f in findings if f["status"] == "ok")
    unresolved_count = sum(1 for f in findings if f["status"] == "unresolved")
    unsafe_count = len(unsafe)
    findings.sort(key=lambda f: (0 if f["status"] in _UNSAFE_STATUSES else 1, f["file"], f["line"]))
    total = len(findings)
    emitted = findings[:max_findings]
    if total > max_findings:
        truncated = True

    unsafe_files: list[str] = []
    for f in unsafe[:max_findings]:
        if f["file"] not in unsafe_files and len(unsafe_files) < _MAX_UNSAFE_FILES:
            unsafe_files.append(f["file"])
    focus = ""
    for src in unsafe[:max_findings]:
        if src.get("_abs"):
            focus = _focus_hint(src["_abs"], max_chars)
            break
    for f in emitted:
        f.pop("_abs", None)

    safe = (unsafe_count == 0)
    return {
        "success": True,
        "op": "audit",
        "func": fname_raw,
        "safe": safe,
        "scanned_files": scanned,
        "call_count": total,
        "ok_count": ok_count,
        "unsafe_count": unsafe_count,
        "unresolved_count": unresolved_count,
        "findings": emitted,
        "unsafe_files": unsafe_files,
        "focus_hint": focus,
        "truncated": truncated,
        "skipped_files": skipped_binary + skipped_syntax,
        "past_action_summary": mark_truncated(
            f"call_site_audit: {fname_raw} safe={str(safe).lower()} calls={total} "
            f"unsafe={unsafe_count} files={scanned}", truncated
        ),
    }


def generate_call_site_audit_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    # An explicit audit_state param wins so a human can seed/transplant state.
    explicit = params.get("audit_state")
    if isinstance(explicit, dict):
        result = explicit
    elif result is None:
        result = tab_result(params)

    fname = params.get("func") or (result or {}).get("func", "")
    capped_fname, _, _ = truncate_text(str(fname), max_chars=200, marker="...")
    request_lines = [f"  Func: {capped_fname}"] if fname else []
    if params.get("paths") or (result or {}).get("paths"):
        raw_paths = params.get('paths') or (result or {}).get('paths')
        capped_paths, _, _ = truncate_text(str(raw_paths), max_chars=200, marker="...")
        request_lines.append(f"  Paths: {capped_paths}")

    def success_lines(res: dict):
        lines = [
            f"  Files: {res.get('scanned_files', 0)}  Calls: {res.get('call_count', 0)}  "
            f"Safe: {'yes' if res.get('safe') else 'no'}  Unsafe: {res.get('unsafe_count', 0)}"
        ]
        if res.get("truncated"):
            lines.append("  (capped: files/findings/chars)")
        rows = []
        for i, f in enumerate((res.get("findings", []) or [])[:50], 1):  # Issue #547
            rows.append(
                f"{i}. {f.get('file', '')}:{f.get('line', 0)} [{f.get('status', '')}] "
                f"— {f.get('reason', '')}"
            )
        lines.append("")
        if not rows:
            lines.append("  (no calls found)")
        else:
            lines.extend(preview_lines(rows, max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS,
                         blank=False, marker="  ... (rows truncated)"))
        if res.get("focus_hint"):
            lines.append("")
            lines.append(f"  Focus: {res['focus_hint']}")
        return lines

    rendered = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"func": "process", "required_pos": <number>, '
        '"keywords": ["retries"], "paths": "core, apps"}.',
    )
    # Issue #295: final backstop so no other field can bypass the per-field caps.
    out, _, _, _ = truncate_lines(rendered, max_lines=50, max_chars=8000)
    return out


class CallSiteAuditHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_call_site_audit_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_call_site_audit(params, cfg, self)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            stored["func"] = result.get("func", params.get("func", ""))
            stored["paths"] = params.get("paths", "")
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {"result": stored, "agent_id": params.get("agent_id", "")},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return action_summary(result, "call_site_audit", (
            f"call_site_audit: {result.get('func', '')} safe={str(result.get('safe')).lower()} "
            f"calls={result.get('call_count', 0)} unsafe={result.get('unsafe_count', 0)}"
        ))
