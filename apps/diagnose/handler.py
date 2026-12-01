from __future__ import annotations
"""Unified failure-diagnosis loop (diagnose SPLIT A fold).
Folds test_report / traceback_explain / bug_repro / failure_cluster plus the
hypothesis_ranker / bisect_hint SPEC sketches into ONE app driven by a `mode`
param: one test-log decoder (report/cluster), one traceback decoder (explain/
repro), one token/score ranker core (causes/blame). State echoes to this app's
own tab under `diagnose_state`; module _STATE is a tab-less fallback. Offline,
stdlib only; no execution and no I/O beyond guarded reads.
"""
import ast, json, math, os, re, textwrap
from collections import Counter
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import resolve_fs_path
from core.app.app_manager import AppHandler

from apps.diagnose._shared import _as_dict, _bool, _cap, _config, _empty_state, _fail, _float, _int, _opts, _read_text, _state_string, _tab_state, _APP_ID, _DEF_CHARS, _DEF_ROWS, _DEF_TOPK, _EMPTY_HINT, _INTERFACE_LINES, _MODES, _STATE, _STATE_KEY
from apps.diagnose.modes_blame import _mode_blame
from apps.diagnose.modes_causes import _mode_causes
from apps.diagnose.modes_cluster import _mode_cluster
from apps.diagnose.modes_explain import _mode_explain
from apps.diagnose.modes_report import _mode_report
from apps.diagnose.modes_repro import _mode_repro
from apps.diagnose.modes_causes import _score_causes  # re-exported (tests import from handler)
from apps.diagnose.modes_cluster import _cluster  # re-exported (tests import from handler)
from apps.diagnose.modes_report import _tokens  # re-exported (tests import from handler)

def execute_diagnose(p, config, state):
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    mode = str(p.get("mode") or "report").strip().lower()
    op = str(p.get("op") or "run").strip().lower()
    rows = _int(p.get("max_rows", config.get("max_rows", _DEF_ROWS)), _DEF_ROWS, 1, 100)
    n = _int(p.get("max_chars", config.get("max_chars", _DEF_CHARS)), _DEF_CHARS, 1, 1000)
    top_k = _int(p.get("top_k", config.get("top_k", _DEF_TOPK)), _DEF_TOPK, 1, 15)
    if op == "clear":
        return {"success": True, "mode": mode, "op": op, "verdict": "cleared", "counts": {},
                "rows": [], "truncated": False, "past_action_summary": "diagnose: cleared", "_state": _empty_state()}
    if op == "list":
        out = [{"name": k, "mode": str(v.get("mode", ""))} for k, v in sorted(state.get("sessions", {}).items())][:rows]
        return {"success": True, "mode": mode, "op": op, "verdict": f"sessions={len(out)}", "counts": {},
                "rows": out, "sessions": out, "truncated": False,
                "past_action_summary": f"diagnose: listed {len(out)} sessions", "_state": state}
    if op != "run":
        return dict(_fail(mode, f"Unknown op: {op}"), op=op)
    if mode not in _MODES:
        return _fail(mode, f"Unknown mode: {mode} (want {', '.join(_MODES)})")
    try:
        if mode == "report":
            text, tr = _read_text(p, config, n * 20)
            result = _mode_report(text, rows, n)
            result["truncated"] = bool(result.get("truncated") or tr)
        elif mode == "explain":
            text, tr = _read_text(p, config, n * 20)
            opt = _opts(p)
            result = _mode_explain(text, str(opt.get("working_dir", ".") or "."), config, rows,
                                   min(10, max(1, n // 24)), opt.get("focus_index"),
                                   _bool(opt.get("include_source", True), True))
            result["truncated"] = bool(result.get("truncated") or tr)
        elif mode == "repro":
            result = _mode_repro(p, config, n)
        elif mode == "cluster":
            result = _mode_cluster(p, rows, n)
        elif mode == "causes":
            result = _mode_causes(p, rows, n, top_k)
        else:
            result = _mode_blame(p, rows, top_k, n, _float(_opts(p).get("recency_weight", 0.3), 0.3, 0.0, 1.0))
    except Exception as e:
        result = _fail(mode, str(e))
    result.update({"success": result.get("success", False), "mode": mode, "op": op,
                   "truncated": bool(result.get("truncated")),
                   "past_action_summary": result.get("past_action_summary", f"diagnose {mode}: done")})
    work = dict(state)
    work.update({"has_executed": True, "last_mode": mode, "last_op": op, "last_error": result.get("error", ""),
                 "truncated": bool(result.get("truncated")),
                 "last": {k: v for k, v in result.items() if not k.startswith("_")}})
    name = str(_opts(p).get("name") or "").strip()[:80]
    if name and result.get("success") and mode in ("cluster", "causes", "blame"):
        sessions = dict(work.get("sessions", {}))
        sessions[name] = {"mode": mode}
        work["sessions"] = sessions
    result["_state"] = work
    result["state_json"] = _state_string(work)
    return result
def generate_diagnose_interface(p, tab_label=None):
    state = _as_dict(p.get(_STATE_KEY))
    last = state.get("last", {}) if isinstance(state.get("last"), dict) else {}
    mode, err = state.get("last_mode") or "report", state.get("last_error") or ""
    result = {"success": not err, "error": err, "mode": mode, **last} if state.get("has_executed") else None
    request = [f"  Mode: {mode}  Verdict: {_cap(last.get('verdict', ''), 120)}"]
    if state.get("truncated"):
        request.append("  ... (truncated)")
    request.append("")
    def success_lines(res):
        # Issue #544: seeded fields are model-controlled — cap display.
        out = [f"  Error: {_cap(str(res['error']), 200)}"] if res.get("error") else []
        if mode == "report":
            for f in (last.get("failures") or [])[:8]:
                out.append(f"  {_cap(str(f.get('name', '')), 60)}: {_cap(str(f.get('reason', '')), 100)}")
        elif mode == "explain":
            for fr in (last.get("frames") or [])[:8]:
                out.append(f"  {_cap(str(fr.get('file', '?')), 200)}:{_cap(str(fr.get('line', '?')), 120)} in {_cap(str(fr.get('func', '')), 60)}")
        elif mode == "repro":
            out.extend("  " + ln for ln in str(last.get("code", "")).splitlines()[:8])
        elif mode == "cluster":
            for c in (last.get("clusters") or [])[:8]:
                out.append(f"  x{c.get('count', 0)} [{c.get('category', '?')}] {_cap(str(c.get('representative', '')), 90)}")
        elif mode == "causes":
            out.append(f"  Top: {_cap(str(last.get('top_cause', '')), 200)}  Tie: {bool(last.get('tie'))}")
            for h in (last.get("hypotheses") or [])[:8]:
                out.append(f"  {h.get('category', '?')} score={h.get('score', 0)} ({_cap(str(h.get('confidence', '')), 200)})")
            if last.get("discriminating_test"):
                out.append("  Next: " + _cap(str(last["discriminating_test"]), 120))
        else:
            for c in (last.get("candidates") or [])[:8]:
                out.append(f"  {_cap(str(c.get('hash', '?')), 120)} {c.get('score', 0)} {_cap(str(c.get('message', '')), 90)}")
        return out
    rendered = build_interface(_APP_ID, tab_label, request, result, success_lines, _EMPTY_HINT)
    return truncate_lines(rendered, max_lines=_INTERFACE_LINES)[0]
class DiagnoseHandler(AppHandler):
    def generate_interface(self, params, tab_label=None):
        return generate_diagnose_interface(params, tab_label=tab_label)
    def execute(self, params):
        agent_id = params.get("agent_id")
        tab_label = params.get("_tab_label") or params.get("tab_label")
        state = _as_dict(params.get(_STATE_KEY))
        if not state:
            state = _tab_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
        if not state and not tab_label:
            state = _STATE.get(str(agent_id or ""), {})
        result = execute_diagnose(params, config=_config(params, self), state=state)
        new_state = result.get("_state", {})
        _STATE[str(agent_id or "")] = dict(new_state)
        if tab_label:
            # The tab is authoritative; do not also pay for the same state in
            # every execute result. Tab-less/offline callers still get it.
            result.pop("state_json", None)
            result["_update_tabs"] = [{"app_id": _APP_ID, "tab_label": tab_label,
                                       "params": {_STATE_KEY: new_state, "agent_id": agent_id}}]
        return result
    def get_action_summary(self, params, result):
        return result.get("past_action_summary") or f"diagnose: {result.get('mode', 'report')}"
