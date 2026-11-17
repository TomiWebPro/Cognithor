"""Read-only change-scope gate for unified diffs.

Define named allow/deny scopes, then check a diff's changed paths against the
named scope (plus traversal and generated-file guards). Emits capped findings,
a `clean` flag and a ready-to-paste focus hint. Named scopes live in an explicit
`scopes_state` param echoed to this app's own tab via _update_tabs — the tab is
the single source of truth (issue #115); no module global. Only
core.app.app_manager.AppHandler and apps._lib.* are imported. No execution,
writes, shell or network.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "scope_guard"
_VALID_OPS = ("define", "check", "list", "clear")
_DEFAULT_SCOPE = "default"
_DEFAULT_DENY = ["*.pyc", "__pycache__/*", "*.tmp", "*.log", ".env*", "*.key", "*.pem"]
_MAX_FILES = 100
_MAX_FINDINGS = 100
_MAX_CHARS = 1000
_MAX_SCOPES = 30
_MAX_TEXT_CHARS = 40_000
_MAX_FILE_BYTES = 512 * 1024
_BINARY_SNIFF_BYTES = 8192
_INTERFACE_LINES = 48
_INTERFACE_CHARS = 4_000
_MAX_OUT_PATHS = 12
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_RE_DIFF_GIT = re.compile(r"^diff --git\s+a/(?P<a>.+?)\s+b/(?P<b>.+?)\s*$")
_RE_PLUS_FILE = re.compile(r"^\+\+\+\s+(?P<file>b/)?(?P<path>.+?)\s*$")
_RE_HUNK = re.compile(r"^@@\s")
_RE_ABS_WIN = re.compile(r"^[A-Za-z]:[\\/]")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, max_chars: int = 200) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text.strip()


def _str_list(value) -> list[str]:
    """Case-preserving list of stripped strings (globs must not fold case)."""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        raw = list(value)
    elif isinstance(value, str):
        raw = value.replace("\n", ",").split(",")
    else:
        raw = [value]
    out: list[str] = []
    for item in raw:
        s = _clean_str(item, 200)
        if s and s not in out:
            out.append(s)
    return out


def _parse_obj(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return dict(parsed) if isinstance(parsed, dict) else None
    return {}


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
    list_tabs = getattr(ctx, "list_open_tabs", None)
    if callable(list_tabs):
        try:
            rows = list_tabs(agent_id, max_tabs=max_tabs)
            if isinstance(rows, list):
                return [_normalise_tab(r) for r in rows]
        except Exception:
            pass
    mgr = getattr(ctx, "_agent_app_mgr", None)
    records = None
    finder = getattr(mgr, "list_open_apps", None)
    if callable(finder):
        try:
            records = finder(agent_id)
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


def _state_from(raw) -> dict:
    parsed = _parse_obj(raw)
    if not isinstance(parsed, dict):
        return {}
    out: dict = {}
    for agent, scopes in parsed.items():
        if isinstance(scopes, dict):
            out[str(agent)] = scopes
    return out


def _scope_overview(state: dict, agent_id: str, max_scopes: int) -> list[dict]:
    scopes = state.get(agent_id, {})
    rows = []
    for sid, spec in list(scopes.items())[:max_scopes]:
        if not isinstance(spec, dict):
            spec = {}
        rows.append({
            "scope_id": sid,
            "allow": list(spec.get("allow", [])),
            "deny": list(spec.get("deny", [])),
        })
    return rows


def _fail(error: str, op: str = "check", scope_id: str = "") -> dict:
    return {
        "success": False,
        "error": error,
        "op": op,
        "scope_id": scope_id,
        "clean": False,
        "changed_count": 0,
        "in_scope_count": 0,
        "out_scope_count": 0,
        "findings": [],
        "out_paths": [],
        "allow_globs": [],
        "deny_globs": [],
        "focus_hint": "",
        "scopes": [],
        "truncated": False,
        "past_action_summary": f"scope_guard failed: {error}",
    }


def _read_diff(params: dict, cfg: dict) -> tuple[str, str, bool]:
    """Return (text, source, truncated). Raises on path/IO errors."""
    text = params.get("text")
    if isinstance(text, str) and text.strip():
        capped, trunc, _ = truncate_text(text, max_chars=_MAX_TEXT_CHARS)
        return capped, "text", trunc

    raw_path = str(params.get("path") or "").strip()
    if not raw_path:
        raise ValueError("no input: pass text or a path-guarded diff file")
    wd = str(params.get("working_dir") or cfg.get("working_dir", ".") or ".").strip() or "."
    candidate = raw_path if os.path.isabs(raw_path) else os.path.join(wd, raw_path)
    resolved = resolve_fs_path(candidate, app_config=cfg, expect="file", must_exist=True)
    with open(resolved, "rb") as fh:
        data = fh.read(_MAX_FILE_BYTES + 1)
    file_trunc = len(data) > _MAX_FILE_BYTES
    if b"\0" in data[:_BINARY_SNIFF_BYTES]:
        raise ValueError("diff file appears to be binary (NUL byte found)")
    content = data[:_MAX_FILE_BYTES].decode("utf-8", errors="replace").replace("\0", "")
    capped, text_trunc, _ = truncate_text(content, max_chars=_MAX_TEXT_CHARS)
    return capped, "path", (file_trunc or text_trunc)


def _normalize_changed_path(raw: str) -> str:
    path = raw.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    path = re.sub(r"/{2,}", "/", path)
    return path


def _is_traversal(path: str) -> bool:
    return path.startswith("/") or bool(_RE_ABS_WIN.match(path)) or ".." in path.split("/")


def _match_glob(path: str, globs: list[str]) -> str:
    base = path.rsplit("/", 1)[-1]
    for g in globs:
        try:
            if fnmatch.fnmatchcase(path, g) or fnmatch.fnmatchcase(base, g):
                return g
        except Exception:
            continue
    return ""


def _focus_hint(path: str, max_chars: int) -> str:
    hint = "read_from_file " + json.dumps(
        {"filePath": path, "max_chars": 2000}, ensure_ascii=False
    )
    capped, _, _ = truncate_text(hint, max_chars=max_chars, marker="")
    return capped


def parse_scope_guard(source: str, allow: list[str], deny: list[str],
                      max_files: int, max_findings: int, max_chars: int) -> dict:
    all_lines = source.splitlines()
    lines = all_lines[:_MAX_TEXT_CHARS]
    lines_trunc = len(all_lines) > len(lines)

    paths: list[str] = []
    seen: set[str] = set()
    files_trunc = False
    for raw in lines:
        m = _RE_DIFF_GIT.match(raw)
        if m:
            p = _normalize_changed_path(m.group("b"))
            if p and p not in seen:
                seen.add(p)
                if len(paths) < max_files:
                    paths.append(p)
                else:
                    files_trunc = True
            continue
        m = _RE_PLUS_FILE.match(raw)
        if m:
            p = _normalize_changed_path(m.group("path"))
            if p and p != "/dev/null" and p not in seen:
                seen.add(p)
                if len(paths) < max_files:
                    paths.append(p)
                else:
                    files_trunc = True

    findings: list[dict] = []
    out_paths: list[str] = []
    for p in paths:
        if _is_traversal(p):
            decision, rule, reason = "out", "traversal", "absolute path or '..' traversal segment"
        else:
            deny_g = _match_glob(p, deny)
            if deny_g:
                decision, rule, reason = "out", "deny", f"matches deny glob '{deny_g}'"
            elif allow and not _match_glob(p, allow):
                decision, rule, reason = "out", "implicit-deny", "not matched by any allow glob"
            elif allow:
                decision, rule, reason = "in", "allow", f"matches allow glob '{_match_glob(p, allow)}'"
            else:
                decision, rule, reason = "in", "default-allow", "no allow globs configured (allow all not denied)"
        findings.append({
            "path": _clean_str(p, max_chars),
            "decision": decision,
            "rule": rule,
            "reason": _clean_str(reason, max_chars),
        })
        if decision == "out" and len(out_paths) < _MAX_OUT_PATHS:
            out_paths.append(p)

    findings.sort(key=lambda f: (0 if f["decision"] == "out" else 1, f["path"]))
    total = len(findings)
    emitted = findings[:max_findings]
    findings_trunc = total > max_findings
    out_scope = sum(1 for f in emitted if f["decision"] == "out")
    in_scope = sum(1 for f in emitted if f["decision"] == "in")
    clean = (out_scope == 0)
    truncated = bool(lines_trunc or files_trunc or findings_trunc)
    focus = _focus_hint(out_paths[0], max_chars) if out_paths else ""
    return {
        "success": True,
        "clean": clean,
        "changed_count": total,
        "in_scope_count": in_scope,
        "out_scope_count": out_scope,
        "findings": emitted,
        "out_paths": out_paths if not findings_trunc else out_paths[:max_findings],
        "allow_globs": list(allow),
        "deny_globs": list(deny),
        "focus_hint": focus,
        "truncated": truncated,
        "past_action_summary": (
            f"scope_guard: clean={str(clean).lower()} files={total} "
            f"in={in_scope} out={out_scope}" + (" (truncated)" if truncated else "")
        ),
    }


def execute_scope_guard(params: dict, cfg: dict,
                        handler: Optional[AppHandler] = None) -> dict:
    max_findings = _clamp_int(params.get("max_findings", cfg.get("max_findings", 40)), 40, 1, _MAX_FINDINGS)
    max_files = _clamp_int(params.get("max_files", cfg.get("max_files", 40)), 40, 1, _MAX_FILES)
    max_chars = _clamp_int(params.get("max_chars", cfg.get("max_chars", 300)), 300, 1, _MAX_CHARS)
    max_scopes = _clamp_int(params.get("max_scopes", cfg.get("max_scopes", 12)), 12, 1, _MAX_SCOPES)

    op = str(params.get("op") or "check").strip().lower()
    if op not in _VALID_OPS:
        return _fail(f"unknown op: {op} (want define|check|list|clear)", op)
    scope_id = _clean_str(params.get("scope_id") or _DEFAULT_SCOPE, 64) or _DEFAULT_SCOPE
    agent_id = _clean_str(params.get("agent_id"), 64)

    state = _state_from(params.get("scopes_state"))
    if not state:
        tab_label = params.get("_tab_label") or params.get("tab_label")
        for tab in _live_tabs(getattr(handler, "ctx", None) if handler else None, agent_id):
            if tab.get("app_id") == _APP_ID and (not tab_label or tab.get("tab_label") == tab_label):
                candidate = _state_from(tab["params"].get("scopes_state"))
                if candidate:
                    state = candidate
                    break

    ag_scopes = state.setdefault(agent_id, {})
    truncated = False

    def fail(err: str) -> dict:
        out = _fail(err, op, scope_id)
        out["scopes_state"] = state
        return out

    if op == "define":
        existing = ag_scopes.get(scope_id) if isinstance(ag_scopes.get(scope_id), dict) else {}
        allow_raw = params.get("allow_globs")
        deny_raw = params.get("deny_globs")
        if allow_raw is None:
            allow = list(existing.get("allow", []))
        else:
            allow = _str_list(allow_raw)
        if deny_raw is None:
            deny = list(existing.get("deny", _DEFAULT_DENY)) if existing else list(_DEFAULT_DENY)
        else:
            deny = _str_list(deny_raw)
        if scope_id not in ag_scopes and len(ag_scopes) >= max_scopes:
            for oldest in list(ag_scopes)[: max(1, max_scopes // 4)]:
                ag_scopes.pop(oldest, None)
            truncated = True
        ag_scopes[scope_id] = {"allow": allow, "deny": deny}
        overview = _scope_overview(state, agent_id, max_scopes)
        return {
            "success": True, "op": "define", "scope_id": scope_id,
            "clean": True, "changed_count": 0, "in_scope_count": 0, "out_scope_count": 0,
            "findings": [], "out_paths": [], "allow_globs": allow, "deny_globs": deny,
            "focus_hint": "", "scopes": overview, "truncated": truncated,
            "scopes_state": state,
            "past_action_summary": (
                f"scope_guard: defined '{scope_id}' allow={len(allow)} deny={len(deny)}"
                + (" (truncated)" if truncated else "")
            ),
        }

    if op == "clear":
        if scope_id:
            ag_scopes.pop(scope_id, None)
        else:
            state[agent_id] = {}
        overview = _scope_overview(state, agent_id, max_scopes)
        return {
            "success": True, "op": "clear", "scope_id": scope_id,
            "clean": True, "changed_count": 0, "in_scope_count": 0, "out_scope_count": 0,
            "findings": [], "out_paths": [], "allow_globs": [], "deny_globs": [],
            "focus_hint": "", "scopes": overview, "truncated": False,
            "scopes_state": state,
            "past_action_summary": f"scope_guard: cleared {scope_id or 'all scopes'}",
        }

    if op == "list":
        overview = _scope_overview(state, agent_id, max_scopes)
        truncated = len(ag_scopes) > max_scopes
        return {
            "success": True, "op": "list", "scope_id": scope_id,
            "clean": True, "changed_count": 0, "in_scope_count": 0, "out_scope_count": 0,
            "findings": [], "out_paths": [], "allow_globs": [], "deny_globs": [],
            "focus_hint": "", "scopes": overview, "truncated": truncated,
            "scopes_state": state,
            "past_action_summary": f"scope_guard: listed {len(overview)} scopes",
        }

    # op == "check"
    scope = ag_scopes.get(scope_id) if isinstance(ag_scopes.get(scope_id), dict) else {}
    allow_raw = params.get("allow_globs")
    deny_raw = params.get("deny_globs")
    allow = _str_list(allow_raw) if allow_raw is not None else list(scope.get("allow", []))
    deny = _str_list(deny_raw) if deny_raw is not None else list(scope.get("deny", _DEFAULT_DENY))
    try:
        source, source_kind, source_trunc = _read_diff(params, cfg)
    except Exception as e:
        raw_path = str(params.get("path") or "")
        if raw_path:
            out = path_error_result(e, raw_path)
            out["scopes_state"] = state
            return out
        return fail(str(e))

    if "diff --git" not in source and "+++" not in source:
        return fail("no unified diff found")

    result = parse_scope_guard(source, allow, deny, max_files, max_findings, max_chars)
    result.update({
        "op": "check", "scope_id": scope_id, "source": source_kind,
        "scopes": _scope_overview(state, agent_id, max_scopes),
        "scopes_state": state,
    })
    result["truncated"] = bool(result.get("truncated")) or source_trunc
    if source_trunc:
        result["past_action_summary"] += " (truncated)"
    return result


def generate_scope_guard_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")
    scope_id = params.get("scope_id") or (result or {}).get("scope_id", "")
    request_lines = []
    if params.get("op"):
        request_lines.append(f"  Op: {params['op']}")
    if scope_id:
        request_lines.append(f"  Scope: {scope_id}")

    def success_lines(res: dict):
        lines: list[str] = []
        if "clean" in res and (res.get("findings") or res.get("changed_count")):
            lines.append(
                f"  Scope: {res.get('scope_id', '')}  Clean: {'yes' if res.get('clean') else 'no'}  "
                f"Files: {res.get('changed_count', 0)} "
                f"(in={res.get('in_scope_count', 0)} out={res.get('out_scope_count', 0)})"
            )
            rows = [
                f"{f.get('path', '')} [{f.get('decision', '')}] {f.get('rule', '')} — {f.get('reason', '')}"
                for f in res.get("findings", [])
            ]
            preview, pre_trunc, _, _ = truncate_lines(
                "\n".join(rows), max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS,
            )
            lines.append("")
            lines.extend("  " + line for line in preview.splitlines())
            if pre_trunc:
                lines.append("  ... (rows truncated)")
            lines.append("")
            lines.append(f"  Allow: {res.get('allow_globs', [])}")
            lines.append(f"  Deny:  {res.get('deny_globs', [])}")
            if res.get("focus_hint"):
                lines.append(f"  Next: {res['focus_hint']}")
        else:
            scopes = res.get("scopes", [])
            lines.append(f"  Scopes: {len(scopes)}")
            for spec in scopes[:12]:
                lines.append(
                    f"  - {spec.get('scope_id', '')}: allow={spec.get('allow', [])} "
                    f"deny={spec.get('deny', [])}"
                )
        if res.get("truncated"):
            lines.append("  (capped: files/findings/scopes/text)")
        return lines

    return build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"op": "define", "scope_id": "fix", '
        '"allow_globs": ["apps/**", "tests/**"]} then {"text": "<unified diff>"}.',
    )


class ScopeGuardHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_scope_guard_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_scope_guard(params, cfg, self)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "scopes_state"
            }
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "scopes_state": result.get("scopes_state", {}),
                    "agent_id": params.get("agent_id", ""),
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"scope_guard failed: {result.get('error', 'unknown error')}"
        return (
            f"scope_guard: {result.get('scope_id', '')} clean={str(result.get('clean')).lower()} "
            f"files={result.get('changed_count', 0)} out={result.get('out_scope_count', 0)}"
        )
