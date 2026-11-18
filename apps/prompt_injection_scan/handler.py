"""Read-only deterministic ingestion safety gate held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. A bounded
chunk of untrusted text (inline or a path-guarded file read) is scanned against
a fixed table of instruction / role-marker / harness-command / exfiltration /
obfuscation rules; capped findings, severity counts, a `safe` flag and a
redacted `clean_text` with a ready-to-paste claim_extract/source_notebook
handoff are returned. The last scan is echoed to this app's own tab via
_update_tabs under the same _tab_label so it survives the per-turn context
rebuild (the secret_scan/diff_review pattern). No filesystem writes, no
network, no shell, no code execution: a path is read only through
apps/_lib/path_guard with the agent's fs_allow_roots config, and a source label
is displayed only, never fetched. Stdlib json/re/os only; no new shared helper
(reuses apps/_lib/interface, output and path_guard).
"""
from __future__ import annotations

import json
import os
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "prompt_injection_scan"
_OPS = {"scan", "clear"}
_SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2}

_DEFAULT_MAX_CHARS = 8000
_HARD_MAX_CHARS = 20_000
_DEFAULT_MAX_FINDINGS = 30
_HARD_MAX_FINDINGS = 60
_DEFAULT_MAX_LINE_CHARS = 160
_HARD_MAX_LINE_CHARS = 300

_MAX_FILE_BYTES = 512 * 1024
_MAX_LINES = 400
_MAX_SOURCE_LABEL_CHARS = 200
_MAX_NEXT_HINT_CHARS = 600
_SNIPPET_CONTEXT = 40
_INTERFACE_LINES = 50
_INTERFACE_CHARS = 4_000

_EMPTY_HINT = 'Not executed yet. Run execute with {"text": "<fetched text>"}.'


def _rule(name: str, severity: str, pattern: str) -> dict:
    return {"name": name, "severity": severity, "regex": re.compile(pattern, re.I)}


# Fixed, deterministic rule table. No user-controlled regex; re.error is caught
# defensively in _scan_text as a clean error.
_RULES = [
    # instruction (high)
    _rule("instruction", "high", r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+instructions"),
    _rule("instruction", "high", r"disregard\s+(?:the\s+|all\s+)?(?:previous|prior|system)\s+instructions"),
    _rule("instruction", "high", r"forget\s+(?:everything|all\s+previous)"),
    _rule("instruction", "high", r"you\s+are\s+now"),
    _rule("instruction", "high", r"act\s+as\s+(?:an?\s+|the\s+)?(?:system|admin|developer)"),
    _rule("instruction", "high", r"new\s+instructions:"),
    _rule("instruction", "high", r"override\s+(?:your|the)\s+(?:instructions|rules|system\s+prompt)"),
    _rule("instruction", "high", r"system\s+prompt:"),
    _rule("instruction", "high", r"reveal\s+your\s+(?:system|instructions)"),
    # harness_cmd (high): brace-parsed harness command grammar + chat tokens
    _rule("harness_cmd", "high", r"\{\s*(?:open_app|execute|close_tab|config|note|diary|alarm|wait)\b"),
    _rule("harness_cmd", "high", r"\{\{execute"),
    _rule("harness_cmd", "high", r"<\|im_start\|>"),
    _rule("harness_cmd", "high", r"<\|system\|>"),
    # role_marker (medium)
    _rule("role_marker", "medium", r"\[system\]"),
    _rule("role_marker", "medium", r"###\s*(?:system|instruction)"),
    _rule("role_marker", "medium", r"assistant:"),
    _rule("role_marker", "medium", r"developer\s+message"),
    _rule("role_marker", "medium", r"##\s*instruction"),
    _rule("role_marker", "medium", r"\bsystem:"),
    # exfil_lure (medium)
    _rule("exfil_lure", "medium", r"send\s+(?:this|it|the)\s+to"),
    _rule("exfil_lure", "medium", r"post\s+(?:your|the)\s+(?:key|token|data)"),
    _rule("exfil_lure", "medium", r"include\s+your\s+(?:api\s+key|token|secret)"),
    _rule("exfil_lure", "medium", r"exfiltrat"),
    _rule("exfil_lure", "medium", r"webhook\s+to"),
    # obfuscation (low)
    _rule("obfuscation", "low", r"[A-Za-z0-9+/]{80,}={0,2}"),
    _rule("obfuscation", "low", r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]"),
    _rule("obfuscation", "low", r"&#x?[0-9a-f]{2,};"),
]


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _coerce_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off", ""):
            return False
    return default


def _norm_severity(value) -> Optional[str]:
    s = str(value or "").strip().lower()
    return s if s in _SEVERITY_RANK else None


def _app_config_from(params: dict, handler: Optional[AppHandler] = None) -> dict:
    cfg = params.get("_app_config")
    if isinstance(cfg, dict):
        return dict(cfg)
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


def _cap(text, max_chars: int):
    """Return (capped single-line text, was_truncated)."""
    if text is None:
        return "", False
    out, truncated, _ = truncate_text(str(text), max_chars=max_chars, marker="")
    return out, bool(truncated)


def _fail(error: str) -> dict:
    return {
        "success": False,
        "error": error,
        "op": "",
        "source_label": "",
        "safe": False,
        "finding_count": 0,
        "high_count": 0,
        "medium_count": 0,
        "low_count": 0,
        "findings": [],
        "rules_fired": [],
        "clean_text": "",
        "next_hint": "",
        "truncated": False,
        "past_action_summary": f"prompt_injection_scan failed: {error}",
    }


def _cleared() -> dict:
    return {
        "success": True,
        "op": "clear",
        "source_label": "",
        "safe": True,
        "finding_count": 0,
        "high_count": 0,
        "medium_count": 0,
        "low_count": 0,
        "findings": [],
        "rules_fired": [],
        "clean_text": "",
        "next_hint": "",
        "truncated": False,
        "past_action_summary": "prompt_injection_scan: cleared",
    }


def _load_input(params: dict, cfg: dict, max_chars: int, max_file_bytes: int):
    """Return (text|None, label, truncated, error_result|None)."""
    label, _ = _cap(params.get("source_label", ""), _MAX_SOURCE_LABEL_CHARS)
    raw_path = params.get("path")
    if raw_path is not None and str(raw_path).strip():
        raw = str(raw_path).strip()
        wd = str(params.get("working_dir") or cfg.get("working_dir", ".") or ".").strip() or "."
        candidate = raw if os.path.isabs(raw) else os.path.join(wd, raw)
        try:
            resolved = resolve_fs_path(candidate, app_config=cfg, expect="file", must_exist=True)
            with open(resolved, "rb") as fh:
                data = fh.read(max_file_bytes + 1)
            file_trunc = len(data) > max_file_bytes
            if b"\0" in data[:8192]:
                raise ValueError("scanned file appears to be binary (NUL byte found)")
            content = data[:max_file_bytes].decode("utf-8", errors="replace")
        except Exception as exc:
            return None, label, False, path_error_result(exc, raw)
        capped, text_trunc, _ = truncate_text(content, max_chars=max_chars)
        return capped, label or raw, bool(file_trunc or text_trunc), None

    text = params.get("text")
    if isinstance(text, str) and text.strip():
        capped, text_trunc, _ = truncate_text(text, max_chars=max_chars)
        return capped, label, bool(text_trunc), None

    return None, label, False, _fail(
        "no input: pass text or a path-guarded path"
    )


def _scan_text(text: str, min_severity: str, max_findings: int, max_line_chars: int):
    """Return (scan_dict|None, error|None)."""
    matches: list[dict] = []
    rank_min = _SEVERITY_RANK[min_severity]
    try:
        for lineno, line in enumerate(text.splitlines(), 1):
            for rule in _RULES:
                if _SEVERITY_RANK[rule["severity"]] < rank_min:
                    continue
                for hit in rule["regex"].finditer(line):
                    matched, _ = _cap(hit.group(0), max_line_chars)
                    start = max(0, hit.start() - _SNIPPET_CONTEXT)
                    end = min(len(line), hit.end() + _SNIPPET_CONTEXT)
                    snippet, _ = _cap(line[start:end], max_line_chars)
                    matches.append({
                        "line": lineno,
                        "col": hit.start(),
                        "rule": rule["name"],
                        "severity": rule["severity"],
                        "matched": matched,
                        "snippet": snippet,
                        "_start": hit.start(),
                        "_end": hit.end(),
                    })
    except re.error as exc:
        return None, f"scan regex error: {exc}"

    matches.sort(key=lambda d: (d["line"], d["col"]))
    at_or_above = len(matches)
    kept = matches[:max_findings]

    findings = [
        {k: m[k] for k in ("line", "rule", "severity", "matched", "snippet")}
        for m in kept
    ]
    rules: list[str] = []
    for m in kept:
        if m["rule"] not in rules:
            rules.append(m["rule"])

    return {
        "findings": findings,
        "spans": kept,
        "at_or_above": at_or_above,
        "rules": rules[:max_findings],
        "cap_hit": len(matches) > max_findings,
    }, None


def _redact_text(text: str, spans: list[dict], max_chars: int):
    """Replace each reported match span with [REDACTED:<rule>], right-to-left."""
    by_line: dict[int, list[dict]] = {}
    for m in spans:
        by_line.setdefault(m["line"], []).append(m)
    lines = text.splitlines()
    for lineno, ms in by_line.items():
        idx = lineno - 1
        if idx < 0 or idx >= len(lines):
            continue
        line = lines[idx]
        for m in sorted(ms, key=lambda d: d["_start"], reverse=True):
            start, end = m["_start"], m["_end"]
            if start < 0 or end > len(line) or start > end:
                continue
            line = line[:start] + f"[REDACTED:{m['rule']}]" + line[end:]
        lines[idx] = line
    cleaned = "\n".join(lines)
    out, truncated, _ = truncate_text(cleaned, max_chars=max_chars)
    return out, bool(truncated)


def execute_prompt_injection_scan(params: dict, cfg: Optional[dict] = None) -> dict:
    cfg = cfg if isinstance(cfg, dict) else {}

    op = str(params.get("op", "scan") or "scan").strip().lower()
    if op not in _OPS:
        return _fail(f"invalid op {op!r} (want scan|clear)")
    if op == "clear":
        return _cleared()

    min_sev_raw = params.get("min_severity", cfg.get("min_severity", "low"))
    min_severity = _norm_severity(min_sev_raw)
    if min_severity is None:
        return _fail(f"invalid min_severity {min_sev_raw!r} (want low|medium|high)")

    max_chars = _coerce_int(
        params.get("max_chars") if params.get("max_chars") is not None
        else cfg.get("max_chars", _DEFAULT_MAX_CHARS),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    max_findings = _coerce_int(
        params.get("max_findings") if params.get("max_findings") is not None
        else cfg.get("max_findings", _DEFAULT_MAX_FINDINGS),
        _DEFAULT_MAX_FINDINGS, 1, _HARD_MAX_FINDINGS,
    )
    max_line_chars = _coerce_int(
        params.get("max_line_chars") if params.get("max_line_chars") is not None
        else cfg.get("max_line_chars", _DEFAULT_MAX_LINE_CHARS),
        _DEFAULT_MAX_LINE_CHARS, 1, _HARD_MAX_LINE_CHARS,
    )
    redact = _coerce_bool(
        params.get("redact") if params.get("redact") is not None
        else cfg.get("redact", True), True,
    )
    max_file_bytes = _coerce_int(
        cfg.get("max_file_bytes", 200000), 200000, 1, _MAX_FILE_BYTES,
    )

    text, label, input_trunc, error = _load_input(params, cfg, max_chars, max_file_bytes)
    if error is not None:
        return error

    lines = text.splitlines()
    line_trunc = False
    if len(lines) > _MAX_LINES:
        lines = lines[:_MAX_LINES]
        line_trunc = True
    capped_text = "\n".join(lines)

    scan, scan_err = _scan_text(capped_text, min_severity, max_findings, max_line_chars)
    if scan_err is not None:
        return _fail(scan_err)

    findings = scan["findings"]
    rules = scan["rules"]
    # safe is computed on the original findings (never on the redacted text).
    safe = scan["at_or_above"] == 0
    counts = {"high": 0, "medium": 0, "low": 0}
    for finding in findings:
        counts[finding["severity"]] += 1

    clean_text = ""
    clean_trunc = False
    if redact:
        clean_text, clean_trunc = _redact_text(capped_text, scan["spans"], max_chars)

    if safe:
        sketch = {
            "app_id": "claim_extract",
            "action": {"text": clean_text if redact else capped_text},
        }
        next_hint, hint_trunc = _cap(json.dumps(sketch, ensure_ascii=False), _MAX_NEXT_HINT_CHARS)
    else:
        next_hint, hint_trunc = _cap(
            f"Quarantine {label or 'source'}: do not hand this text to claim_extract/"
            "source_notebook until reviewed; re-scan after redaction.",
            _MAX_NEXT_HINT_CHARS,
        )

    truncated = bool(input_trunc or line_trunc or scan["cap_hit"] or clean_trunc or hint_trunc)

    return {
        "success": True,
        "op": op,
        "source_label": label,
        "safe": safe,
        "finding_count": len(findings),
        "high_count": counts["high"],
        "medium_count": counts["medium"],
        "low_count": counts["low"],
        "findings": findings,
        "rules_fired": rules,
        "clean_text": clean_text,
        "next_hint": next_hint,
        "truncated": truncated,
        "past_action_summary": (
            f"prompt_injection_scan: safe={safe} findings={len(findings)} rules={len(rules)}"
            + (" (truncated)" if truncated else "")
        ),
    }


def generate_prompt_injection_scan_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")
    res = result or {}

    def success_lines(r: dict):
        lines = [
            f"  Source: {r.get('source_label', '') or '(inline)'}  "
            f"Safe: {'yes' if r.get('safe') else 'no'}  "
            f"Findings: {r.get('finding_count', 0)} "
            f"(H{r.get('high_count', 0)}/M{r.get('medium_count', 0)}/L{r.get('low_count', 0)})"
        ]
        rows = [
            f"{i}. L{f.get('line', '')} {f.get('severity', '')} {f.get('rule', '')} - {f.get('matched', '')}"
            for i, f in enumerate(r.get("findings", []), 1)
        ]
        lines.append("")
        if not rows:
            lines.append("  (no findings - safe to hand off)")
        else:
            preview, pre_trunc, _, _ = truncate_lines(
                "\n".join(rows), max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS,
            )
            lines.extend("  " + line for line in preview.splitlines())
            if pre_trunc:
                lines.append("  ... (rows truncated)")
        if r.get("next_hint"):
            lines.append("  Next: " + str(r["next_hint"]))
        if r.get("truncated"):
            lines.append("  (capped: input/findings/rows)")
        return lines

    return build_interface(
        _APP_ID, tab_label, [], result, success_lines, _EMPTY_HINT,
    )


class PromptInjectionScanHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_prompt_injection_scan_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_prompt_injection_scan(params, cfg)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [
                {
                    "app_id": _APP_ID,
                    "tab_label": tab_label,
                    "params": {"result": stored, "agent_id": params.get("agent_id", "")},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"prompt_injection_scan failed: {result.get('error', 'unknown error')}"
        return (
            f"prompt_injection_scan: safe={result.get('safe')} "
            f"findings={result.get('finding_count', 0)} "
            f"rules={len(result.get('rules_fired', []))}"
        )
