"""Read-only pre-commit credential scanner: capped findings + `ok` gate.

No subprocess, no writes, no execution, no network. Input is explicit text (e.g.
a `text_diff` diff) or one or more path-guarded files; secrets are never echoed
in clear (every finding carries a redacted snippet). Only
core.app.app_manager.AppHandler and apps._lib.* are imported.
"""
from __future__ import annotations

import math
import os
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "secret_scan"
_MAX_FINDINGS = 30
_MAX_TEXT_CHARS = 20_000
_MAX_FILE_BYTES = 512 * 1024
_MAX_PATH_CHARS = 400
_MAX_REASON_CHARS = 200
_ENTROPY_MIN_LEN = 12
_ENTROPY_MAX_LEN = 256
_INTERFACE_MAX_LINES = 50
_INTERFACE_MAX_CHARS = 4_000

_RE_PEM = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----", re.I)
_RE_AWS = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_RE_SLACK = re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")
_RE_GITHUB = re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{16,}\b")
_RE_BEARER = re.compile(r"\bBearer\s+([A-Za-z0-9._~+/=-]{10,})", re.I)
_RE_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")
_RE_ASSIGN = re.compile(
    r"(api[_-]?key|secret|token|password|passwd|pwd)\s*[:=]\s*['\"]?([^\s'\"',;]+)",
    re.I,
)
_RE_QUOTED = re.compile(r"['\"]([A-Za-z0-9+/=_\-]{12,256})['\"]")
_RE_PLACEHOLDER = re.compile(
    r"(example|dummy|sample|xxx+|placeholder|changeme|<[^>]+>|\$\{[^}]+\}|\*\*\*)",
    re.I,
)


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _coerce_float(value, default: float, lo: float, hi: float) -> float:
    try:
        f = float(value)
    except (TypeError, ValueError):
        f = default
    if math.isnan(f):
        f = default
    return max(lo, min(hi, f))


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


def _fail(error: str) -> dict:
    return {
        "success": False,
        "error": error,
        "findings": [],
        "finding_count": 0,
        "scanned": 0,
        "ok": False,
        "git_hint": "",
        "truncated": False,
        "past_action_summary": f"secret_scan failed: {error}",
    }


def _as_paths(raw) -> list[str]:
    if isinstance(raw, (list, tuple)):
        return [str(p).strip() for p in raw if str(p).strip()]
    if isinstance(raw, str) and raw.strip():
        return [p.strip() for p in raw.replace("\n", ",").split(",") if p.strip()]
    return []


def _clean_value(value: str) -> str:
    return str(value).strip().strip("'\"`,;")


def _is_placeholder(value: str) -> bool:
    return bool(_RE_PLACEHOLDER.search(value))


def _redact(value: str) -> str:
    """Mask the middle of a value so a finding is readable but not a leak."""
    v = str(value)
    n = len(v)
    if n <= 6:
        return "*" * n
    if n <= 12:
        return v[:2] + "*" * (n - 4) + v[-2:]
    return v[:4] + "*" * 8 + v[-4:]


def _entropy(value: str) -> float:
    if not value:
        return 0.0
    counts: dict[str, int] = {}
    for ch in value:
        counts[ch] = counts.get(ch, 0) + 1
    n = len(value)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


def _read_sources(params: dict, cfg: dict, max_chars: int, max_file_bytes: int):
    """Return (units, scanned, truncated, error). units = [(path_label, text)]."""
    text = params.get("text")
    if isinstance(text, str) and text.strip():
        capped, trunc, _ = truncate_text(text, max_chars=max_chars)
        return [("text", capped)], 1, trunc, None

    paths = _as_paths(params.get("paths"))
    if not paths:
        return [], 0, False, (
            ValueError("no input: pass text or a list of path-guarded files (paths)"),
            "",
        )

    wd = str(params.get("working_dir") or cfg.get("working_dir", ".") or ".").strip() or "."
    units: list[tuple[str, str]] = []
    truncated = False
    for raw in paths:
        candidate = raw if os.path.isabs(raw) else os.path.join(wd, raw)
        try:
            resolved = resolve_fs_path(candidate, app_config=cfg, expect="file", must_exist=True)
            with open(resolved, "rb") as fh:
                data = fh.read(max_file_bytes + 1)
            file_trunc = len(data) > max_file_bytes
            if b"\0" in data[:8192]:
                raise ValueError("scanned file appears to be binary (NUL byte found)")
            content = data[:max_file_bytes].decode("utf-8", errors="replace")
            capped, text_trunc, _ = truncate_text(content, max_chars=max_chars)
            label, _, _ = truncate_text(raw, max_chars=_MAX_PATH_CHARS, marker="")
            units.append((label, capped))
            truncated = truncated or file_trunc or text_trunc
        except Exception as e:
            return [], 0, False, (e, raw)
    return units, len(units), truncated, None


def parse_findings(text: str, path_label: str, min_entropy: float, allow_placeholders: bool) -> list[dict]:
    findings: list[dict] = []
    seen: set[tuple[int, str]] = set()

    for lineno, line in enumerate(text.splitlines(), 1):
        candidates: list[tuple[str, str, str]] = []

        m = _RE_PEM.search(line)
        if m:
            candidates.append(("private_key", m.group(0), "PEM private key header"))
        for pattern, kind, reason in (
            (_RE_AWS, "aws_key", "AWS access key id"),
            (_RE_SLACK, "slack_token", "Slack token"),
            (_RE_GITHUB, "github_token", "GitHub token"),
            (_RE_JWT, "jwt", "JSON Web Token"),
        ):
            for hit in pattern.finditer(line):
                candidates.append((kind, hit.group(0), reason))
        for hit in _RE_BEARER.finditer(line):
            candidates.append(("bearer_token", hit.group(1), "Bearer authorization token"))
        for hit in _RE_ASSIGN.finditer(line):
            key, value = hit.group(1).strip(), _clean_value(hit.group(2))
            if value:
                candidates.append(("assignment", value, f"{key} assignment"))
        for hit in _RE_QUOTED.finditer(line):
            value = _clean_value(hit.group(1))
            if len(value) < _ENTROPY_MIN_LEN or len(value) > _ENTROPY_MAX_LEN:
                continue
            score = _entropy(value)
            if score >= min_entropy:
                candidates.append(("entropy_candidate", value, f"high Shannon entropy {score:.2f}"))

        for kind, value, reason in candidates:
            value = _clean_value(value)
            if not value or (allow_placeholders and _is_placeholder(value)):
                continue
            dedupe = (lineno, value)
            if dedupe in seen:
                continue
            seen.add(dedupe)
            reason, _, _ = truncate_text(reason, max_chars=_MAX_REASON_CHARS, marker="")
            findings.append({
                "path": path_label,
                "line": lineno,
                "type": kind,
                "reason": reason,
                "redacted": _redact(value),
            })
    return findings


def execute_secret_scan(params: dict, cfg: Optional[dict] = None) -> dict:
    cfg = cfg if isinstance(cfg, dict) else {}
    raw_max = params.get("max_findings")
    max_findings = _coerce_int(
        raw_max if raw_max is not None else cfg.get("max_findings", 12), 12, 1, _MAX_FINDINGS,
    )
    raw_entropy = params.get("min_entropy")
    min_entropy = _coerce_float(
        raw_entropy if raw_entropy is not None else cfg.get("min_entropy", 4.0), 4.0, 0.0, 8.0,
    )
    raw_placeholders = params.get("allow_placeholders")
    allow_placeholders = _coerce_bool(
        raw_placeholders if raw_placeholders is not None else cfg.get("allow_placeholders", True),
        True,
    )
    max_file_bytes = _coerce_int(cfg.get("max_file_bytes", 200000), 200000, 1, _MAX_FILE_BYTES)

    units, scanned, source_trunc, error = _read_sources(
        params, cfg, _MAX_TEXT_CHARS, max_file_bytes,
    )
    if error is not None:
        err, raw_path = error
        if raw_path:
            return path_error_result(err, raw_path)
        return _fail(str(err))

    all_findings: list[dict] = []
    for path_label, text in units:
        all_findings.extend(parse_findings(text, path_label, min_entropy, allow_placeholders))

    ok = not all_findings
    cap_hit = len(all_findings) > max_findings
    findings = all_findings[:max_findings]
    truncated = bool(source_trunc or cap_hit)
    git_hint = ""
    if findings:
        git_hint = truncate_text(
            f"Review {len(findings)} finding(s) before git commit; confirm each is safe first.",
            max_chars=300, marker="",
        )[0]

    result = {
        "success": True,
        "findings": findings,
        "finding_count": len(findings),
        "scanned": scanned,
        "ok": ok,
        "git_hint": git_hint,
        "truncated": truncated,
        "source": "text" if params.get("text") else "paths",
        "past_action_summary": (
            f"secret_scan: ok={ok} findings={len(findings)}"
            + (" (truncated)" if truncated else "")
        ),
    }
    if result["source"] == "text":
        result["text_chars"] = len(str(params.get("text", "")))
    else:
        result["paths"] = _as_paths(params.get("paths"))
    return result


def generate_secret_scan_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")
    res = result or {}

    request_lines: list[str] = []
    if params.get("paths") or res.get("paths"):
        raw_paths = params.get("paths") or res.get("paths")
        request_lines.append(f"  Paths: {', '.join(_as_paths(raw_paths))}")
    elif params.get("text") or res.get("source") == "text":
        n = res.get("text_chars") or (len(str(params.get("text", ""))) if params.get("text") else 0)
        request_lines.append(f"  Input: text ({n} chars)")

    def success_lines(r: dict):
        lines = [
            f"  Findings: {r.get('finding_count', 0)}  ok={r.get('ok')}  "
            f"scanned={r.get('scanned', 0)}"
        ]
        if r.get("git_hint"):
            lines.append(f"  {r['git_hint']}")
        if r.get("truncated"):
            lines.append("  (capped: findings/input)")
        rows = []
        for i, f in enumerate(r.get("findings", []), 1):
            rows.append(
                f"{i}. {f.get('path', '')}:{f.get('line', '')}  "
                f"{f.get('type', '')}  {f.get('redacted', '')}"
            )
        lines.append("")
        if not rows:
            lines.append("  (no findings - clear to commit)")
        else:
            preview, pre_trunc, _, _ = truncate_lines(
                "\n".join(rows), max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS,
            )
            lines.extend("  " + line for line in preview.splitlines())
            if pre_trunc:
                lines.append("  ... (rows truncated)")
        lines.append("  Verify: re-run after fixing findings.")
        return lines

    return build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"text": "<diff or file content>"} '
        'or {"paths": ["src/app.py"]}.',
    )


class SecretScanHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_secret_scan_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_secret_scan(params, cfg)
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
            return f"secret_scan failed: {result.get('error', 'unknown error')}"
        return f"secret_scan: ok={result.get('ok')} findings={result.get('finding_count', 0)}"
