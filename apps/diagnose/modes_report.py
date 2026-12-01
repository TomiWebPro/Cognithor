from __future__ import annotations
"""diagnose modes_report: _tokens, _mode_report (split from handler.py, issue #349)."""
import ast, json, math, os, re, textwrap
from collections import Counter
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text, mark_truncated
from apps._lib.path_guard import resolve_fs_path
from core.app.app_manager import AppHandler

from apps.diagnose._shared import *  # noqa: F401,F403

def _tokens(text):
    return {t for t in R["token"].findall(str(text).lower()) if len(t) > 2 and t not in _STOPWORDS}
# ------------------------------ report ------------------------------
def _mode_report(text, rows, n):
    lines = text.splitlines()
    summary = {}
    for key, name in (("passed", "passed_n"), ("failed", "failed_n"),
                      ("errors", "errors_n"), ("skipped", "skipped_n")):
        for ln in lines:
            m = R[name].search(ln)
            if m:
                summary[key] = int(m.group(1))
    for ln in lines:
        m = R["fail_sum"].search(ln)
        if m:
            summary["failed"] = int(m.group(1))
            if m.group(2):
                summary["errors"] = int(m.group(2))
        m = R["ran_n"].search(ln)
        if m and "total" not in summary:
            summary["total"] = int(m.group(1))
    failures, npass, nfail, nerr, nskip = [], 0, 0, 0, 0
    found, cap = bool(summary), False
    for idx, ln in enumerate(lines):
        if R["decoration"].match(ln) or R["fail_paren"].match(ln):
            continue
        name = reason = kind = ""
        m = R["py_failed"].match(ln) or R["py_error"].match(ln)
        if m:
            kind = "errors" if R["py_error"].match(ln) else "failed"
            name, reason = m.group(1).strip(), (m.group(2) or "").strip()
        else:
            m = R["fail_colon"].match(ln) or R["go_fail"].match(ln)
            if m:
                kind, name, reason = "failed", m.group(1).strip(), ""
            elif R["skipped"].match(ln):
                nskip += 1
                found = True
                continue
            elif (R["py_passed"].match(ln) or R["go_pass"].match(ln)
                  or R["go_ok"].match(ln) or R["generic_pass"].match(ln)):
                npass += 1
                found = True
                continue
            elif R["generic_fail"].match(ln):
                kind, name, reason = "failed", ln.strip()[:300], ""
        if not kind:
            continue
        found = True
        if kind == "errors": nerr += 1
        else: nfail += 1
        if len(failures) < rows:
            snips = [x.strip() for x in lines[idx + 1: idx + 7] if x.strip() and x[:1].isspace()][:6]
            failures.append({"name": _cap(name, 300), "reason": _cap(reason, 300),
                             "snippet": truncate_text("\n".join(snips), max_chars=n, marker=" ...[t]")[0]})
        else:
            cap = True
    if not found:
        return _fail("report", "no test result lines found")
    passed, failed = summary.get("passed", npass), summary.get("failed", nfail)
    errors, skipped = summary.get("errors", nerr), summary.get("skipped", nskip)
    ok = failed == 0 and errors == 0
    verdict = f"passed={passed} failed={failed} errors={errors} skipped={skipped} ok={ok}"
    return {"success": True, "mode": "report", "ok": ok, "verdict": verdict,
            "counts": {"passed": passed, "failed": failed, "errors": errors, "skipped": skipped},
            "failures": failures, "rows": failures,
            "cluster_params": _paste({"mode": "cluster", "failures_json": json.dumps(failures)}),
            "truncated": bool(cap),
            "past_action_summary": mark_truncated(f"diagnose report: {verdict}", cap)}
# ------------------------------ explain ------------------------------
