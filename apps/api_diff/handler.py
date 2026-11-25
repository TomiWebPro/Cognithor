"""api_diff — read-only public-API surface snapshot + breaking-change guard.

AST-only: parses path-guarded Python files, never imports or executes them.
State (the baseline surface + label) lives in this app's own tab so it survives
the per-turn context rebuild; an explicit ``surface_state`` param wins for
seed/transplant. No I/O beyond guarded file reads, no writes, no network.
"""
from __future__ import annotations

import ast
import fnmatch
import json
import os
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "api_diff"
_OPS = {"snapshot", "diff", "clear"}
_DEFAULT_NAME = "baseline"
# #221: local stand-in for gate-owned apps/_lib/scan.py::collect_source_paths.
# Canonical exclude set; gate owns the shared copy (see proposals/_lib-requests.md).
_DEFAULT_EXCLUDE_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    ".pytest_cache", ".mypy_cache", ".tox", "dist", "build",
}
_MAX_FILE_BYTES = 512 * 1024
_MAX_TOTAL_BYTES = 8 * 1024 * 1024
_MAX_FILES = 300
_MAX_SYMBOLS = 400
_MAX_FINDINGS = 120
_MAX_CHARS = 1000
_MAX_SURFACE_JSON_CHARS = 12000
_INTERFACE_LINES = 50
_INTERFACE_CHARS = 4_000
_BINARY_SNIFF_BYTES = 8192
_RISK_RANK = {"high": 0, "medium": 1, "low": 2}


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


def _fail(error: str, op: str = "", name: str = "") -> dict:
    return {
        "success": False,
        "op": op,
        "name": name,
        "error": error,
        "findings": [],
        "call_site_hints": [],
        "focus_hint": "",
        "surface_json": "",
        "symbol_count": 0,
        "previous_count": 0,
        "added_count": 0,
        "removed_count": 0,
        "changed_count": 0,
        "safe": False,
        "breaking_count": 0,
        "truncated": False,
        "past_action_summary": f"api_diff failed: {error}",
    }


def _read_source(fp: str, byte_cap: int):
    """Return (utf-8 text or None, truncated). Skips binary/oversized files."""
    try:
        if os.path.getsize(fp) > byte_cap:
            return None, True
        with open(fp, "rb") as fh:
            data = fh.read(byte_cap + 1)
    except OSError:
        return None, False
    if len(data) > byte_cap:
        return None, True
    if b"\0" in data[:_BINARY_SNIFF_BYTES]:
        return None, False
    return data.decode("utf-8", errors="replace"), False


def _unparse(node) -> str:
    try:
        return ast.unparse(node)
    except Exception:
        return getattr(node, "id", None) or getattr(node, "attr", "") or ""


def _sig_descriptor(node) -> dict:
    """Compact, comparable signature descriptor for a function/method."""
    a = node.args
    posonly = list(getattr(a, "posonlyargs", []))
    all_pos = posonly + list(a.args)
    defaults = list(a.defaults)
    first_default = len(all_pos) - len(defaults)
    keywords = [arg.arg for arg in all_pos]
    kw_defaults = [all_pos[i].arg for i in range(first_default, len(all_pos))]
    kwonly = [arg.arg for arg in a.kwonlyargs]
    required_kwonly = [arg.arg for arg, d in zip(a.kwonlyargs, a.kw_defaults) if d is None]
    keywords += kwonly
    required_keywords = [arg.arg for arg in all_pos[:first_default]] + required_kwonly
    return {
        "required_pos": first_default,
        "optional_pos": len(defaults),
        "keywords": keywords,
        "kw_defaults": kw_defaults,
        "kwonly": kwonly,
        "required_keywords": required_keywords,
        "varargs": a.vararg.arg if a.vararg else "",
        "kwargs": a.kwarg.arg if a.kwarg else "",
    }


def _all_exports(tree) -> Optional[list[str]]:
    """Public __all__ string entries, or None when no __all__ is declared."""
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets):
            continue
        if isinstance(node.value, (ast.List, ast.Tuple, ast.Set)):
            return [e.value for e in node.value.elts
                    if isinstance(e, ast.Constant) and isinstance(e.value, str)]
        return []
    return None


def _collect_file_surface(tree, relpath: str, public_only: bool, respect_all: bool,
                          symbols: dict, max_symbols: int) -> bool:
    """Add public symbols from one module to ``symbols``. Returns truncated flag."""
    truncated = False

    def visible(name: str) -> bool:
        return bool(name) and (not public_only or not name.startswith("_"))

    def add(name: str, kind: str, sig: Optional[dict]) -> None:
        nonlocal truncated
        if not visible(name):
            return
        if name in symbols:
            return
        if len(symbols) >= max_symbols:
            truncated = True
            return
        symbols[name] = {"name": name, "file": relpath, "kind": kind, "sig": sig}

    for child in tree.body:
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            add(child.name, "function", _sig_descriptor(child))
        elif isinstance(child, ast.ClassDef):
            add(child.name, "class", None)
            for member in child.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    add(f"{child.name}.{member.name}", "method", _sig_descriptor(member))
        elif isinstance(child, ast.Assign):
            for target in child.targets:
                if isinstance(target, ast.Name):
                    add(target.id, "constant", None)
        elif isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):
            add(child.target.id, "constant", None)

    if respect_all:
        exports = _all_exports(tree)
        if exports is not None:
            cur = symbols.get("__exports__")
            names = list(cur["value"]) if cur and "value" in cur else []
            for ex in exports:
                if ex not in names:
                    names.append(ex)
            symbols["__exports__"] = {"name": "__exports__", "file": relpath,
                                      "kind": "exports", "sig": None, "value": names}
    return truncated


def _extract_surface(path: str, cfg: dict, file_glob: str, exclude_dirs,
                     public_only: bool, respect_all: bool, max_files: int,
                     max_symbols: int):
    """Resolve + parse a guarded file/dir into a surface dict.

    Returns (surface, root, truncated, error). Raises on path-guard denial /
    IO errors (caller converts via path_error_result); a SyntaxError comes back
    as a clean error string with surface=None.
    """
    base = str(cfg.get("working_dir") or ".").strip() or "."
    raw = str(path).strip() if path else base
    candidate = raw if os.path.isabs(raw) else os.path.join(base, raw)
    is_dir = os.path.isdir(candidate)
    root = resolve_fs_path(candidate, app_config=cfg, default=base,
                           must_exist=True, expect="dir" if is_dir else "file")

    # #221: enforce max_files *during* the walk. The old collect-then-slice
    # form walked the whole tree and could never set `truncated` (the slice
    # had already removed the excess). Gate owns the shared walker; this is
    # the local stand-in until it lands.
    if is_dir:
        files: list[str] = []
        excluded = _DEFAULT_EXCLUDE_DIRS | set(_split_names(exclude_dirs))
        truncated = False
        for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
            if truncated:
                break
            dirnames[:] = sorted((d for d in dirnames if d not in excluded), key=str.lower)
            for name in sorted(filenames, key=str.lower):
                if not fnmatch.fnmatch(name, file_glob):
                    continue
                if len(files) >= max_files:
                    truncated = True
                    break
                files.append(os.path.join(dirpath, name))
    else:
        files = [root]
        truncated = False

    symbols: dict = {}
    total_bytes = 0
    for fp in files:
        if not _within(os.path.realpath(fp), root):
            continue
        text, file_trunc = _read_source(fp, _MAX_FILE_BYTES)
        truncated = truncated or file_trunc
        if text is None:
            continue
        total_bytes += len(text)
        if total_bytes > _MAX_TOTAL_BYTES:
            truncated = True
            break
        try:
            tree = ast.parse(text)  # parse only — never import/execute
        except SyntaxError as e:
            return None, root, False, (
                f"syntax error in {os.path.basename(fp)}: {e.msg} (line {e.lineno})"
            )
        relpath = os.path.relpath(fp, root) if is_dir else os.path.basename(fp)
        truncated = _collect_file_surface(
            tree, relpath, public_only, respect_all, symbols, max_symbols
        ) or truncated

    exports = None
    ex = symbols.pop("__exports__", None)
    if ex is not None:
        exports = ex.get("value", [])
    surface = {"symbols": symbols, "exports": exports, "files": len(files)}
    return surface, root, truncated, None


def _parse_surface(raw) -> Optional[dict]:
    if not raw:
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("symbols"), dict):
        return None
    return data


def _surface_json(surface: dict) -> tuple[str, bool]:
    text = json.dumps(surface, ensure_ascii=False, separators=(",", ":"))
    capped, was_trunc, _ = truncate_text(text, max_chars=_MAX_SURFACE_JSON_CHARS,
                                         marker="...")
    return capped, was_trunc


def _sig_changed(old: Optional[dict], new: Optional[dict]):
    """Return (changed, high_risk, detail) for two signature descriptors."""
    if old is None or new is None:
        return True, True, "signature added or removed"
    high = False
    reasons: list[str] = []
    if new.get("required_pos", 0) > old.get("required_pos", 0):
        high = True
        reasons.append("new required positional parameter(s)")
    if new.get("optional_pos", 0) < old.get("optional_pos", 0):
        high = True
        reasons.append("optional positional parameter(s) removed")
    old_kw, new_kw = set(old.get("keywords", [])), set(new.get("keywords", []))
    removed_kw = old_kw - new_kw
    if removed_kw:
        high = True
        reasons.append("keyword(s) removed: " + ",".join(sorted(removed_kw)))
    lost_def = set(old.get("kw_defaults", [])) - set(new.get("kw_defaults", []))
    if lost_def:
        high = True
        reasons.append("default(s) removed: " + ",".join(sorted(lost_def)))
    if old.get("varargs") and not new.get("varargs"):
        high = True
        reasons.append("*args removed")
    if old.get("kwargs") and not new.get("kwargs"):
        high = True
        reasons.append("**kwargs removed")
    if not reasons and (
        old.get("required_pos") != new.get("required_pos")
        or old.get("optional_pos") != new.get("optional_pos")
        or old.get("keywords") != new.get("keywords")
        or old.get("kwonly") != new.get("kwonly")
        or old.get("varargs") != new.get("varargs")
        or old.get("kwargs") != new.get("kwargs")
    ):
        reasons.append("signature parameters changed")
    return bool(reasons), high, "; ".join(reasons)


def _compare_surfaces(base: dict, cur: dict, root: str, max_findings: int,
                      max_chars: int) -> dict:
    base_syms = base.get("symbols", {})
    cur_syms = cur.get("symbols", {})
    findings: list[dict] = []
    breaking_names: list[str] = []
    removed_names: set[str] = set()

    def row(name, rec, change, risk, detail):
        detail, _, _ = truncate_text(detail, max_chars=max_chars, marker="...")
        findings.append({
            "name": name,
            "file": rec.get("file", ""),
            "kind": rec.get("kind", ""),
            "change": change,
            "risk": risk,
            "detail": detail,
        })

    for name, bd in base_syms.items():
        if name not in cur_syms:
            row(name, bd, "removed", "high", "public symbol no longer present")
            breaking_names.append(name)
            removed_names.add(name)
            continue
        cd = cur_syms[name]
        if bd.get("kind") != cd.get("kind"):
            row(name, bd, "kind_changed", "high",
                f"{bd.get('kind', '')} -> {cd.get('kind', '')}")
            breaking_names.append(name)
            continue
        if (bd.get("kind") in ("function", "method", "class")
                and (bd.get("sig") is not None or cd.get("sig") is not None)):
            changed, high, detail = _sig_changed(bd.get("sig"), cd.get("sig"))
            if changed:
                row(name, bd, "signature_changed", "high" if high else "medium", detail)
                breaking_names.append(name)

    added_count = 0
    for name in cur_syms:
        if name not in base_syms:
            added_count += 1
            row(name, cur_syms[name], "added", "low", "new public symbol")

    for ex in (base.get("exports") or []):
        if cur.get("exports") is None:
            break
        if ex not in (cur.get("exports") or []) and ex not in removed_names:
            row(ex, {"file": "", "kind": "export"}, "export_removed", "high",
                "name removed from __all__")
            breaking_names.append(ex)

    findings.sort(key=lambda f: (_RISK_RANK.get(f["risk"], 9), f["name"]))
    truncated = len(findings) > max_findings
    findings = findings[:max_findings]

    hints: list[dict] = []
    for name in breaking_names:
        rec = base_syms.get(name)
        if not rec or not isinstance(rec.get("sig"), dict):
            continue
        sig = rec["sig"]
        hints.append({
            "op": "audit",
            "func": name,
            "required_pos": sig.get("required_pos", 0),
            "optional_pos": sig.get("optional_pos", 0),
            "keywords": list(sig.get("keywords", [])),
            "required_keywords": list(sig.get("required_keywords", [])),
        })
        if len(hints) >= max_findings:
            break

    focus_hint = ""
    if breaking_names:
        first = base_syms.get(breaking_names[0], {})
        fp = os.path.join(root, first.get("file", "")) if first.get("file") else root
        focus_hint, _, _ = truncate_text(
            json.dumps({"filePath": fp}, ensure_ascii=False),
            max_chars=max_chars, marker="...",
        )

    breaking = sum(1 for f in findings if f["risk"] in ("high", "medium"))
    removed = sum(1 for f in findings if f["change"] == "removed")
    changed = sum(1 for f in findings
                  if f["change"] in ("signature_changed", "kind_changed", "export_removed"))
    return {
        "findings": findings,
        "call_site_hints": hints,
        "focus_hint": focus_hint,
        "safe": breaking == 0,
        "breaking_count": breaking,
        "removed_count": removed,
        "changed_count": changed,
        "added_count": added_count,
        "truncated": truncated,
    }


def _field(rec, name: str, default=None):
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
    raw_params = _field(rec, "params")
    if raw_params:
        try:
            params = json.loads(raw_params) or {}
        except (ValueError, TypeError):
            params = {}
    if not isinstance(params, dict):
        params = {}
    return {
        "app_id": _clean_str(_field(rec, "app_id"), 64),
        "tab_label": _clean_str(_field(rec, "tab_label"), 80) or None,
        "params": params,
    }


def _live_tabs(ctx, agent_id: str, max_tabs: int = 40) -> list[dict]:
    """Read the agent's open tabs through the injected context (read-only)."""
    if not agent_id:
        return []
    # Issue #143: read own tab state through the controlled context accessor
    # instead of hardcoded SQL against the frozen `agent_open_apps` table.
    try:
        rows = ctx.list_open_tabs(agent_id, max_tabs=max_tabs) or []
    except Exception:
        rows = []
    return [_normalise_tab(r) for r in rows]


def _baseline_from(params: dict, handler: Optional[AppHandler]) -> Optional[dict]:
    """Resolve the baseline: explicit surface_state wins, else this tab's state."""
    raw = params.get("surface_state")
    baseline = _parse_surface(raw) if raw else None
    if baseline is not None:
        return baseline
    agent_id = _clean_str(params.get("agent_id"), 64)
    tab_label = params.get("_tab_label") or params.get("tab_label")
    for tab in _live_tabs(getattr(handler, "ctx", None) if handler else None, agent_id):
        if tab.get("app_id") == _APP_ID and (not tab_label or tab.get("tab_label") == tab_label):
            candidate = _parse_surface(tab["params"].get("baseline_json"))
            if candidate is not None:
                return candidate
    return None


def execute_api_diff(params: dict, cfg: dict,
                     handler: Optional[AppHandler] = None) -> dict:
    op = str(params.get("op") or "snapshot").strip().lower()
    if op not in _OPS:
        return _fail(f"unknown op: {op} (want snapshot|diff|clear)", op)
    name = _clean_str(params.get("name") or _DEFAULT_NAME, 64) or _DEFAULT_NAME
    max_files = _coerce_int(params.get("max_files", cfg.get("max_files", 100)), 100, 1, _MAX_FILES)
    max_symbols = _coerce_int(params.get("max_symbols", cfg.get("max_symbols", 200)), 200, 1, _MAX_SYMBOLS)
    max_findings = _coerce_int(params.get("max_findings", 60), 60, 1, _MAX_FINDINGS)
    max_chars = _coerce_int(params.get("max_chars", cfg.get("max_chars", 300)), 300, 1, _MAX_CHARS)
    file_glob = _clean_str(params.get("file_glob") or "*.py", 120) or "*.py"
    exclude_dirs = params.get("exclude_dirs", cfg.get("exclude_dirs"))
    public_only = _as_bool(params.get("public_only"), True)
    respect_all = _as_bool(params.get("respect_all"), True)

    if op == "clear":
        return {
            "success": True, "op": "clear", "name": name,
            "symbol_count": 0, "previous_count": 0,
            "added_count": 0, "removed_count": 0, "changed_count": 0,
            "findings": [], "call_site_hints": [], "focus_hint": "",
            "safe": True, "breaking_count": 0, "surface_json": "",
            "baseline_json": "", "truncated": False,
            "past_action_summary": f"api_diff: cleared baseline '{name}'",
        }

    baseline = None
    if op == "diff":
        baseline = _baseline_from(params, handler)
        if baseline is None:
            return _fail("no baseline snapshot (run op=snapshot or pass surface_state)", op, name)

    try:
        surface, root, file_trunc, err = _extract_surface(
            params.get("path", ""), cfg, file_glob, exclude_dirs, public_only,
            respect_all, max_files, max_symbols,
        )
    except Exception as e:
        out = path_error_result(e, params.get("path", ""))
        out.update({
            "op": op, "name": name, "findings": [], "call_site_hints": [],
            "focus_hint": "", "surface_json": "", "symbol_count": 0,
            "previous_count": 0, "added_count": 0, "removed_count": 0,
            "changed_count": 0, "safe": False, "breaking_count": 0,
            "truncated": False,
            "past_action_summary": f"api_diff failed: {out.get('error', '')}",
        })
        return out
    if err:
        out = _fail(err, op, name)
        out["path"] = str(params.get("path", ""))
        return out
    if surface is None:
        return _fail("no readable Python files at path", op, name)

    surface_json, json_trunc = _surface_json(surface)
    truncated = bool(file_trunc or json_trunc)
    symbols = surface.get("symbols", {})
    base_syms = baseline.get("symbols", {}) if baseline else {}
    result = {
        "success": True,
        "op": op,
        "name": name,
        "path": root,
        "symbol_count": len(symbols),
        "surface_json": surface_json,
        "baseline_json": surface_json,
    }

    if op == "snapshot":
        result.update({
            "previous_count": 0, "added_count": 0, "removed_count": 0,
            "changed_count": 0, "findings": [], "call_site_hints": [],
            "focus_hint": "", "safe": True, "breaking_count": 0,
            "truncated": truncated,
            "past_action_summary": (
                f"api_diff: snapshotted '{name}' symbols={len(symbols)}"
                + (" (truncated)" if truncated else "")
            ),
        })
        return result

    # op == "diff" — compare against the baseline, then re-baseline to current.
    diff = _compare_surfaces(baseline, surface, root, max_findings, max_chars)
    result.update({
        "previous_count": len(base_syms),
        "findings": diff["findings"],
        "call_site_hints": diff["call_site_hints"],
        "focus_hint": diff["focus_hint"],
        "safe": diff["safe"],
        "breaking_count": diff["breaking_count"],
        "added_count": diff["added_count"],
        "removed_count": diff["removed_count"],
        "changed_count": diff["changed_count"],
        "truncated": truncated or diff["truncated"],
        "past_action_summary": (
            f"api_diff: diff '{name}' safe={'yes' if diff['safe'] else 'no'} "
            f"breaking={diff['breaking_count']} symbols={len(symbols)}/{len(base_syms)}"
            + (" (truncated)" if (truncated or diff["truncated"]) else "")
        ),
    })
    return result


def generate_api_diff_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    op = params.get("op") or (result or {}).get("op", "")
    request_lines: list[str] = []
    if op:
        request_lines.append(f"  Op: {op}")

    def success_lines(res: dict):
        lines = [
            f"  Base: {res.get('name', '')}  Symbols: {res.get('symbol_count', 0)}"
            f"/{res.get('previous_count', '')}  Safe: {'yes' if res.get('safe') else 'no'}"
            f"  Breaking: {res.get('breaking_count', 0)}",
        ]
        rows = [
            f"{f.get('change', '')}: {f.get('name', '')} "
            f"({f.get('risk', '')}, {f.get('detail', '')})"
            for f in res.get("findings", [])
        ]
        if rows:
            preview, pre_trunc, _, _ = truncate_lines(
                "\n".join(rows), max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS,
            )
            lines.append("")
            lines.extend("  " + line for line in preview.splitlines())
            if pre_trunc:
                lines.append("  ... (rows truncated)")
        if res.get("call_site_hints"):
            lines.append(f"  Call-site hints: {len(res['call_site_hints'])}")
        if res.get("focus_hint"):
            lines.append(f"  Focus: {res['focus_hint']}")
        if res.get("truncated"):
            lines.append("  (capped: files/symbols/findings/details)")
        return lines

    return build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"op":"snapshot","path":"apps"} then '
        'edit a file and execute with {"op":"diff","path":"apps"}.',
    )


class ApiDiffHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_api_diff_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_api_diff(params, cfg, self)

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "baseline_json"
            }
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "baseline_json": result.get("baseline_json", ""),
                    "name": result.get("name", ""),
                    "agent_id": params.get("agent_id", ""),
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"api_diff failed: {result.get('error', 'unknown error')}"
        return (
            f"api_diff: safe={'yes' if result.get('safe') else 'no'} "
            f"breaking={result.get('breaking_count', 0)} symbols={result.get('symbol_count', 0)}"
        )
