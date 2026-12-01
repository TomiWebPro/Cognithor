from __future__ import annotations
"""diagnose modes_cluster: _cluster, _mode_cluster (split from handler.py, issue #349)."""
import ast, json, math, os, re, textwrap
from collections import Counter
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import resolve_fs_path
from core.app.app_manager import AppHandler

from apps.diagnose._shared import *  # noqa: F401,F403

def _cluster(failures, threshold, rows, n):
    cnt, parent = len(failures), list(range(len(failures)))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    shingles = [text_shingles(f.get("tokens", [])) for f in failures]
    for i in range(cnt):
        for j in range(i + 1, cnt):
            if round(dice(shingles[i], shingles[j]), 4) >= threshold:
                a, b = find(i), find(j)
                if a != b:
                    parent[max(a, b)] = min(a, b)
    groups = {}
    for i in range(cnt):
        groups.setdefault(find(i), []).append(i)
    raw = []
    for idxs in groups.values():
        rep = failures[min(idxs)]
        members, seen = [], set()
        for i in sorted(idxs):
            nm = failures[i].get("name") or f"failure#{i + 1}"
            if nm not in seen:
                seen.add(nm)
                members.append(nm)
        raw.append({"representative": _cap(rep["signature"], n), "category": rep["kind"],
                    "members": members, "count": len(idxs),
                    "reason": _CATEGORY_REASON.get(rep["kind"], "unclassified error signature"),
                    "_message": rep["message"], "_traceback": rep["traceback"],
                    "_path": rep["path"], "_line": rep.get("line", 1), "_kind": rep["kind"]})
    raw.sort(key=lambda r: (-r["count"], r["representative"]))
    truncated = len(raw) > rows
    raw = raw[:rows]
    return ([{k: v for k, v in r.items() if not k.startswith("_")} for r in raw],
            raw[0] if raw else {}, bool(truncated))
def _mode_cluster(p, rows, n):
    threshold = _float(_opts(p).get("threshold", 0.55), 0.55, 0.0, 1.0)
    failures, err, ftr = _normalize_failures(p.get("failures_json"), rows, n,
                                             _bool(_opts(p).get("failed_only", True), True))
    if err:
        return _fail("cluster", err)
    clusters, top, ctr = _cluster(failures, threshold, min(rows, 20), n)
    counts = {}
    for f in failures:
        counts[f["kind"]] = counts.get(f["kind"], 0) + 1
    grouped = sum(c["count"] for c in clusters if c["count"] > 1)
    repro_hint = explain_hint = selector_hint = ""
    if top:
        exc = _KIND_EXC.get(top.get("_kind", "other"), "Exception")
        msg, path, line = top.get("_message", ""), top.get("_path") or "<unknown>.py", int(top.get("_line", 1) or 1)
        tb = top.get("_traceback") or ""
        if 'File "' not in tb:
            tb = f'Traceback (most recent call last):\n  File "{path}", line {line}, in <module>\n{exc}: {msg}'
        source = f"def reproduce():\n    raise {exc}({json.dumps(msg, ensure_ascii=False)})\n"
        repro_hint = _paste({"mode": "repro", "exception_type": exc, "message": msg, "line": 2, "source": source})
        explain_hint = _paste({"mode": "explain", "text": tb})
        selector_hint = _paste({"mode": "select", "paths": top.get("members", [])})
    causes_params = _paste({"mode": "causes", "failures_json": json.dumps(failures),
                            "evidence_json": json.dumps({"symptoms": " ".join(f.get("message", "") for f in failures)[:600]})})
    return {"success": True, "mode": "cluster", "verdict": f"causes={len(clusters)} grouped={grouped}",
            "counts": {"failure_count": len(failures), "grouped_count": grouped,
                       "singletons": sum(1 for c in clusters if c["count"] == 1), "category_counts": counts},
            "clusters": clusters, "rows": clusters, "distinct_causes": len(clusters),
            "top_cause": f"{top.get('category', '?')}: {top.get('representative', '')}" if top else "",
            "repro_hint": repro_hint, "explain_hint": explain_hint, "selector_hint": selector_hint,
            "causes_params": causes_params, "truncated": bool(ftr or ctr),
            "past_action_summary": f"diagnose cluster: failures={len(failures)} causes={len(clusters)} "
                                   f"grouped={grouped} top={top.get('category', 'other') if top else 'none'}"}
# ------------------------------ causes ------------------------------
