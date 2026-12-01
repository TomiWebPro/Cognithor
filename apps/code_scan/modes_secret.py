from __future__ import annotations
"""code_scan modes_secret: _clean_value
_is_placeholder
_redact
_entropy
_secret_lines
run_secret (split from handler.py, issue #349)."""
import ast, fnmatch, glob, json, math, os, re, sys, time
from collections import Counter
from typing import Optional
from apps._lib.output import truncate_text, truncate_lines
from apps._lib.path_guard import (path_error_result, resolve_fs_path,
                                  service_path_error)

from apps.code_scan._shared import *  # noqa: F401,F403

def _clean_value(v): return str(v).strip().strip("'\"`,;")
def _is_placeholder(v): return bool(_RE_PLACEHOLDER.search(v))
def _redact(v):
    v = str(v); n = len(v)
    if n <= 6: return "*" * n
    if n <= 12: return v[:2] + "*" * (n - 4) + v[-2:]
    return v[:4] + "*" * 8 + v[-4:]
def _entropy(v):
    if not v: return 0.0
    counts = Counter(v); n = len(v)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())
def _secret_lines(params, cfg):
    text = params.get("text")
    label = "inline"
    if isinstance(text, str) and text.strip():
        capped, t, _ = truncate_text(text, max_chars=MAX_TEXT)
        return [(label, capped)], []
    pats = _str_list(params.get("paths"))
    if not pats:
        raw = str(params.get("path") or "").strip()
        if raw: pats = [raw]
    if not pats: raise ValueError("no input: pass text or path(s)")
    wd = str(params.get("working_dir") or cfg.get("working_dir", ".") or ".").strip() or "."
    out, issues = [], []
    for fp in _collect_paths(pats, cfg, wd, issues):
        # Issue #529: belt-and-braces — _collect_paths already denies these.
        if service_path_error(os.path.realpath(fp)):
            continue
        try:
            with open(fp, "rb") as fh: data = fh.read(MAX_BYTES + 1)
        except OSError: continue
        if b"\0" in data[:8192]: continue
        out.append((os.path.relpath(fp, wd), data[:MAX_BYTES].decode("utf-8", errors="replace")))
    if not out and not issues: raise ValueError("no readable input files")
    return out, issues
def run_secret(params, cfg, mfiles, mf, mc, floor, fail_on):
    min_entropy = _coerce_float(params.get("min_entropy"), 4.0, 0.0, 8.0)
    allow_ph = _as_bool(params.get("allow_placeholders"), True)
    lines, issues = _secret_lines(params, cfg)
    tr = bool(issues)
    findings, seen, scanned = [], set(), 0
    for label, text in lines:
        scanned += 1
        for lineno, line in enumerate(text.splitlines()[:MAX_LINES], 1):
            cands = []
            m = _RE_PEM.search(line)
            if m: cands.append(("private_key", m.group(0), "PEM private key header", "critical"))
            for rx, kind, reason, sev in ((_RE_AWS, "aws_key", "AWS access key id", "critical"), (_RE_SLACK, "slack_token", "Slack token", "critical"), (_RE_GITHUB, "github_token", "GitHub token", "critical"), (_RE_JWT, "jwt", "JSON Web Token", "critical")):
                for h in rx.finditer(line): cands.append((kind, h.group(0), reason, "critical"))
            for h in _RE_BEARER.finditer(line): cands.append(("bearer_token", h.group(1), "Bearer authorization token", "critical"))
            for h in _RE_ASSIGN.finditer(line):
                cands.append(("assignment", h.group(2), f"{h.group(1)} assignment", "high"))
            for h in _RE_QUOTED.finditer(line):
                v = _clean_value(h.group(1))
                if 12 <= len(v) <= 256 and _entropy(v) >= min_entropy:
                    cands.append(("entropy_candidate", v, "high Shannon entropy", "medium"))
            for kind, value, reason, sev in cands:
                value = _clean_value(value)
                if not value or (allow_ph and _is_placeholder(value)): continue
                if (lineno, value) in seen: continue
                seen.add((lineno, value))
                findings.append(_finding(severity=sev, rule=kind, file=label, line=lineno,
                                         symbol="", message=_capstr(reason, mc), reason=_capstr(reason, mc)))
    skipped = [{"path": str(i.get("path", "")), "reason": str(i.get("reason", ""))} for i in issues] if isinstance(issues, list) else []
    return _finish("secret", findings, scanned, skipped, fail_on, floor, mf, mc, tr,
                   {"redacted_top": _redact(_capstr(list(seen)[-1][1], 60)) if seen else ""})

# --------------------------------------------------------------------------- #
# complexity
# --------------------------------------------------------------------------- #
