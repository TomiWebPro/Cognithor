"""sast_scan — deterministic, read-only AST static-application-security auditor.

Parses (never executes) path-guarded working-dir ``.py`` files — or a bounded
inline ``sources`` list — runs a fixed, documented table of AST detectors and
emits capped ``{file,line,kind,rule,severity,reason,snippet}`` findings, per-
severity counts, a ``safe`` flag, a ``must_review`` list and ready-to-paste
``read_from_file`` / ``change_impact`` / ``change_scorecard`` params. Pure
stdlib, read-only: no shell, writes, network or execution of scanned code.
Results are echoed into this app's own tab via ``_update_tabs``.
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

_APP_ID = "sast_scan"
_VALID_OPS = ("audit", "list", "clear")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MAX_FILE_BYTES = 512 * 1024
_MAX_TOTAL_BYTES = 8 * 1024 * 1024
_MAX_FILES_CAP = 40
_MAX_ROWS_CAP = 60
_MAX_CHARS_CAP = 300
_MAX_SKIPPED_CAP = 40
_INTERFACE_LINES = 50
_INTERFACE_CHARS = 4_000
_EMPTY_HINT = 'Not executed yet. Execute with {"sources":"[{\\"name\\":\\"x.py\\",\\"code\\":\\"...\\"}]"} (or "paths").'

# fixed detector table: rule id -> severity
_RULES = {
    "eval_exec": "high",
    "shell_true": "high",
    "unsafe_deserialize": "high",
    "sql_string_build": "high",
    "weak_crypto": "medium",
    "broad_except_pass": "medium",
    "assert_validation": "medium",
    "dynamic_import": "medium",
    "unbounded_network": "medium",
    "hardcoded_path": "low",
}
_SEV_RANK = {"low": 1, "medium": 2, "high": 3}
_SEV_ORDER = ("low", "medium", "high")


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
    if isinstance(raw, (list, tuple)):
        return list(raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError) as exc:
            # allow a simple comma list for `paths`
            if field == "paths":
                return [p.strip() for p in raw.split(",") if p.strip()]
            raise ValueError(f"{field} must be a JSON list: {exc}") from exc
        if isinstance(parsed, (list, tuple)):
            return list(parsed)
    raise ValueError(f"{field} must be a JSON list")


def _parse_sources(raw) -> list[dict]:
    items = _parse_list(raw, "sources")
    out: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("sources entries must be {name, code} objects")
        name = item.get("name")
        code = item.get("code")
        if not isinstance(name, str) or not isinstance(code, str):
            raise ValueError("sources entries must be {name, code} strings")
        out.append({"name": name, "code": code})
    return out


def _parse_paths(raw) -> list[str]:
    items = _parse_list(raw, "paths")
    out: list[str] = []
    for item in items:
        if not isinstance(item, str):
            raise ValueError("paths must be a list of strings")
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


# --------------------------------------------------------------------------- #
# guarded file discovery + reading
# --------------------------------------------------------------------------- #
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


def _snippet(text: str, lineno: int, max_chars: int) -> str:
    lines = text.splitlines()
    if 1 <= lineno <= len(lines):
        return _clean(lines[lineno - 1], max_chars)
    return ""


# --------------------------------------------------------------------------- #
# AST detectors (fixed, deterministic table)
# --------------------------------------------------------------------------- #
def _call_name(func) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        base = _call_name(func.value)
        return f"{base}.{func.attr}" if base else func.attr
    return ""


def _const(node) -> bool:
    return isinstance(node, ast.Constant)


def _func_ranges(tree):
    ranges = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end = getattr(node, "end_lineno", None) or node.lineno
            ranges.append((node.lineno, end, node.name))
    return ranges


def _enclosing(ranges, lineno: int) -> str:
    best = None
    for start, end, name in ranges:
        if start <= lineno <= end:
            if best is None or (end - start) < (best[1] - best[0]):
                best = (start, end, name)
    return best[2] if best else ""


def _detect(tree, rel: str, text: str, rules_set: set, max_chars: int) -> list[dict]:
    """Run the fixed rule table over one parsed unit; return raw findings."""
    findings: list[dict] = []

    def add(node, rule: str, reason: str) -> None:
        findings.append({
            "file": rel,
            "line": int(getattr(node, "lineno", 0) or 0),
            "kind": rule,
            "rule": rule,
            "severity": _RULES[rule],
            "reason": _clean(reason, max_chars),
            "snippet": _snippet(text, int(getattr(node, "lineno", 0) or 0), max_chars),
            "_func": _enclosing(ranges, int(getattr(node, "lineno", 0) or 0)),
        })

    ranges = _func_ranges(tree)

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = _call_name(node.func)

            if "eval_exec" in rules_set and name in ("eval", "exec", "compile"):
                if node.args and not _const(node.args[0]):
                    add(node, "eval_exec", "eval/exec/compile with non-constant argument")

            if "shell_true" in rules_set and (
                name in ("os.system", "os.popen")
                or name.startswith("subprocess.")
            ):
                shell_kw = any(
                    kw.arg == "shell" and isinstance(kw.value, ast.Constant)
                    and kw.value.value is True
                    for kw in node.keywords
                )
                non_list_cmd = bool(node.args) and not isinstance(
                    node.args[0], (ast.List, ast.Tuple))
                if shell_kw or non_list_cmd:
                    add(node, "shell_true", "shell execution via shell=True or non-list command")

            if "unsafe_deserialize" in rules_set and name in (
                "pickle.load", "pickle.loads", "marshal.load", "marshal.loads",
                "yaml.load", "jsonpickle.decode",
            ):
                if name != "yaml.load" or not any(
                    kw.arg in ("Loader", "loader") for kw in node.keywords
                ):
                    add(node, "unsafe_deserialize", "unsafe deserialization of untrusted data")

            if "sql_string_build" in rules_set and name.split(".")[-1] in (
                "execute", "executemany",
            ) and node.args:
                arg = node.args[0]
                built = (
                    isinstance(arg, ast.JoinedStr)
                    or (isinstance(arg, ast.BinOp) and isinstance(arg.op, (ast.Add, ast.Mod)))
                    or (isinstance(arg, ast.Call) and _call_name(arg.func).endswith(".format"))
                )
                if built:
                    add(node, "sql_string_build", "SQL built by string formatting")

            if "weak_crypto" in rules_set and name in (
                "hashlib.md5", "hashlib.sha1",
            ):
                add(node, "weak_crypto", "weak hash (md5/sha1) for security-sensitive data")
            if "weak_crypto" in rules_set and name == "hashlib.new" and node.args \
                    and _const(node.args[0]) \
                    and str(node.args[0].value).lower() in ("md5", "sha1"):
                add(node, "weak_crypto", "weak hash (md5/sha1) via hashlib.new")

            if "dynamic_import" in rules_set and name in (
                "__import__", "importlib.import_module",
            ):
                if node.args and not _const(node.args[0]):
                    add(node, "dynamic_import", "dynamic import with non-constant module name")

            if "unbounded_network" in rules_set and name in (
                "requests.get", "requests.post", "requests.put", "requests.request",
                "requests.delete", "urlopen", "urllib.request.urlopen",
                "httpx.get", "httpx.post",
            ):
                if not any(kw.arg == "timeout" for kw in node.keywords):
                    add(node, "unbounded_network", "network call without a timeout")

        elif isinstance(node, ast.ExceptHandler) and "broad_except_pass" in rules_set:
            broad = node.type is None
            if isinstance(node.type, ast.Name) and node.type.id in (
                "Exception", "BaseException",
            ):
                broad = True
            if isinstance(node.type, ast.Attribute) and node.type.attr in (
                "Exception", "BaseException",
            ):
                broad = True
            body = node.body
            only_pass = len(body) == 1 and (
                isinstance(body[0], ast.Pass)
                or (isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)
                    and body[0].value.value.strip() in ("...", "..."))
            )
            if broad and only_pass:
                add(node, "broad_except_pass", "broad except with pass/ellipsis body")

        elif isinstance(node, ast.Assert) and "assert_validation" in rules_set:
            userish = ("input", "request", "param", "user", "arg")
            names = [
                n.id.lower() for n in ast.walk(node.test) if isinstance(n, ast.Name)
            ]
            if any(any(u in nm for u in userish) for nm in names):
                add(node, "assert_validation", "assert used for user-input validation")

        elif isinstance(node, ast.Constant) and "hardcoded_path" in rules_set \
                and isinstance(node.value, str):
            val = node.value
            if val.startswith("/home/") or val.startswith("/etc/") \
                    or re.match(r"^[A-Za-z]:\\", val):
                add(node, "hardcoded_path", "absolute filesystem path literal")
    return findings


# --------------------------------------------------------------------------- #
# core execution
# --------------------------------------------------------------------------- #
def _fail(error: str, op: str = "audit") -> dict:
    return {
        "success": False,
        "op": op,
        "files_scanned": 0, "rows": [],
        "counts": {"high": 0, "medium": 0, "low": 0},
        "safe": True, "must_review": [], "focus_hint": "", "impact_hint": "",
        "gate_hint": "", "rules_used": [], "skipped": [], "truncated": False,
        "error": error,
        "past_action_summary": f"sast_scan failed: {error}",
    }


def _run_audit(params: dict, cfg: dict, op: str) -> dict:
    max_files = _coerce_int(
        params.get("max_files", cfg.get("max_files", 20)), 20, 1, _MAX_FILES_CAP)
    max_rows = _coerce_int(
        params.get("max_rows", cfg.get("max_rows", 25)), 25, 1, _MAX_ROWS_CAP)
    max_chars = _coerce_int(
        params.get("max_chars", cfg.get("max_chars", 200)), 200, 1, _MAX_CHARS_CAP)
    floor = str(params.get("severity_floor", cfg.get("severity_floor", "low"))).strip().lower()
    if floor not in _SEV_ORDER:
        return _fail(f"bad severity_floor: {floor} (want low|medium|high)", op)
    floor_rank = _SEV_RANK[floor]
    base = str(params.get("working_dir") or cfg.get("working_dir") or ".").strip() or "."

    try:
        inline = _parse_sources(params.get("sources", cfg.get("sources", "[]")))
        paths = _parse_paths(params.get("paths", cfg.get("paths", "[]")))
        rule_list = _parse_list(params.get("rules", cfg.get("rules", "[]")), "rules")
    except ValueError as exc:
        return _fail(str(exc), op)

    rules_set: set[str]
    if rule_list:
        unknown = [r for r in rule_list if r not in _RULES]
        if unknown:
            return _fail(f"unknown rule ids: {unknown}", op)
        rules_set = set(str(r) for r in rule_list)
    else:
        rules_set = set(_RULES)
    rules_used = [r for r in _RULES if r in rules_set]

    skipped: list[dict] = []
    truncated = False
    parsed: list[tuple[str, str]] = []

    if inline:
        for src in inline:
            parsed.append((_clean(src["name"], max_chars), src["code"]))
    elif paths:
        total_bytes = 0
        for raw in paths:
            try:
                resolved = resolve_fs_path(
                    raw if os.path.isabs(raw) else os.path.join(base, raw),
                    app_config=cfg, default=base, must_exist=False)
            except (PathAccessError, Exception) as exc:
                out = path_error_result(exc, raw)
                out.update(_fail(out.get("error", str(exc)), op))
                out["success"] = False
                return out
            text, file_trunc, reason = _read_source(resolved, _MAX_FILE_BYTES)
            truncated = truncated or file_trunc
            if text is None:
                if reason:
                    skipped.append({"path": _clean(raw, max_chars),
                                    "reason": _clean(reason, max_chars)})
                continue
            total_bytes += len(text)
            if total_bytes > _MAX_TOTAL_BYTES:
                truncated = True
                break
            parsed.append((_clean(raw, max_chars), text))
    else:
        return _fail("no sources or paths supplied", op)

    if len(parsed) > max_files:
        truncated = True
        parsed = parsed[:max_files]

    findings: list[dict] = []
    for rel, text in parsed:
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            skipped.append({
                "path": rel,
                "reason": _clean(f"syntax error line {exc.lineno}: {exc.msg}", max_chars),
            })
            continue
        findings.extend(_detect(tree, rel, text, rules_set, max_chars))
    if len(skipped) > _MAX_SKIPPED_CAP:
        truncated = True
        skipped = skipped[:_MAX_SKIPPED_CAP]

    findings = [f for f in findings if _SEV_RANK[f["severity"]] >= floor_rank]
    findings.sort(key=lambda f: (-_SEV_RANK[f["severity"]], f["line"], f["rule"], f["file"]))
    counts = {"high": 0, "medium": 0, "low": 0}
    for f in findings:
        counts[f["severity"]] += 1
    high_rules: list[str] = []
    for f in findings:
        if f["severity"] == "high" and f["rule"] not in high_rules:
            high_rules.append(f["rule"])

    rows = findings[:max_rows]
    if len(findings) > len(rows):
        truncated = True
    clean_rows = [{k: v for k, v in f.items() if not k.startswith("_")} for f in rows]
    safe = counts["high"] == 0
    must_review = high_rules[:max_rows]

    focus_hint = ""
    impact_hint = ""
    if rows:
        top = rows[0]
        focus_hint = json.dumps({
            "app_id": "read_from_file",
            "action": {"filePath": top["file"], "line": top["line"]},
        }, ensure_ascii=False)
        enclosing = top.get("_func", "")
        impact_hint = json.dumps({
            "app_id": "change_impact",
            "action": {"target": enclosing,
                       "paths": os.path.basename(top["file"]),
                       "working_dir": os.path.dirname(top["file"]) or base,
                       "op": "build"},
        }, ensure_ascii=False) if enclosing else ""
    else:
        focus_hint = "no findings at this severity floor"
    gate_hint = json.dumps({
        "results": {"sast_scan": {"safe": safe}},
    }, ensure_ascii=False)

    summary = (
        f"sast_scan: files={len(parsed)} high={counts['high']} "
        f"medium={counts['medium']} low={counts['low']} safe={'yes' if safe else 'no'}"
        + (" (truncated)" if truncated else "")
    )
    return {
        "success": True,
        "op": op,
        "files_scanned": len(parsed),
        "rows": clean_rows,
        "counts": counts,
        "safe": safe,
        "must_review": must_review,
        "focus_hint": focus_hint,
        "impact_hint": impact_hint,
        "gate_hint": gate_hint,
        "rules_used": rules_used,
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


def _live_tabs(ctx, agent_id: str, max_tabs: int = 200) -> list[dict]:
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
    for key in ("result", "last_result", "audit_state"):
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
            candidate = tab["params"].get("audit_state")
        state = _parse_obj(candidate)
        if state is not None and state.get("success") is not None:
            return state
    return None


def _empty_result(op: str) -> dict:
    return {
        "success": True,
        "op": op,
        "files_scanned": 0, "rows": [],
        "counts": {"high": 0, "medium": 0, "low": 0},
        "safe": True, "must_review": [], "focus_hint": "", "impact_hint": "",
        "gate_hint": "", "rules_used": [], "skipped": [], "truncated": False,
        "past_action_summary": f"sast_scan: {op} (empty)",
    }


def execute_sast_scan(params: dict, cfg: dict,
                      handler: Optional[AppHandler] = None) -> dict:
    op = str(params.get("op") or "audit").strip().lower()
    if op not in _VALID_OPS:
        return _fail(f"unknown op: {op} (want {'|'.join(_VALID_OPS)})", op)

    if op == "clear":
        result = _empty_result("clear")
        result["hint"] = "audit state cleared; run op=audit to repopulate"
        return result

    if op == "list":
        prior = _prior_result(params, handler)
        if prior is None:
            return _fail("no audit result in tab state (run op=audit first)", op)
        prior = dict(prior)
        prior["op"] = "list"
        prior["past_action_summary"] = (
            f"sast_scan (list): rows={len(prior.get('rows', []))} "
            f"safe={'yes' if prior.get('safe') else 'no'}"
        )
        return prior

    return _run_audit(params, cfg, op)


# --------------------------------------------------------------------------- #
# interface + handler
# --------------------------------------------------------------------------- #
def generate_sast_scan_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    request_lines: list[str] = []
    if params.get("sources"):
        request_lines.append("  Mode: inline sources")
    elif params.get("paths"):
        request_lines.append(f"  Paths: {params['paths']}")

    def success_lines(res: dict):
        counts = res.get("counts", {}) or {}
        lines = [
            f"  Files: {res.get('files_scanned', 0)}  "
            f"High: {counts.get('high', 0)}  Medium: {counts.get('medium', 0)}  "
            f"Low: {counts.get('low', 0)}  Safe: {'yes' if res.get('safe') else 'no'}",
        ]
        rows: list[str] = []
        for f in res.get("rows", []):
            rows.append(
                f"{f.get('severity', '')} {f.get('rule', '')} "
                f"{f.get('file', '')}:{f.get('line', '')} {f.get('reason', '')}")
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
        if res.get("focus_hint"):
            lines.append(f"  Next: {res['focus_hint']}")
        if res.get("impact_hint"):
            lines.append(f"  Impact: {res['impact_hint']}")
        if res.get("gate_hint"):
            lines.append(f"  Gate: {res['gate_hint']}")
        hint = res.get("hint")
        if hint:
            lines.append(f"  Hint: {hint}")
        if res.get("truncated"):
            lines.append("  (capped: files/rows/chars)")
        return lines

    return build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT,
    )


class SastScanHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_sast_scan_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_sast_scan(params, cfg, self)

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "paths": params.get("paths", "[]"),
                    "agent_id": params.get("agent_id", ""),
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"sast_scan failed: {result.get('error', 'unknown error')}"
        counts = result.get("counts", {}) or {}
        return (
            f"sast_scan: files={result.get('files_scanned', 0)} "
            f"high={counts.get('high', 0)} safe={'yes' if result.get('safe') else 'no'}"
        )
