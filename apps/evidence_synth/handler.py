from __future__ import annotations
"""Unified evidence-synthesis app (evidence_synth SPLIT A fold): one offline,
read-only tab-state app folding claim_extract/evidence_passage/grounding_check/
source_notebook/evidence_matrix/claim_cluster/claim_verdict/citation_builder
into `mode` extract|locate|verify|notebook|matrix|cluster|verdict|cite. Four
shared internals, one copy: doc-cache (locate+verify), stance fold (matrix+
verdict), token-overlap core (extract+cluster), canonical-URL (notebook+cite).
Stdlib only; no execution/writes/network; last report echoes to own tab.
"""
import json
import math
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.evidence_synth._shared import _app_config_from, _as_obj, _cap, _caps, _empty_state, _fail, _load_state, _opts, _tab_state, _STATE, _STATE_KEY
from apps.evidence_synth._shared import _APP_ID, _EMPTY_HINT, _INTERFACE_LINES, _MODES, _STATE_KEY
from apps.evidence_synth.modes_extract import _run_extract  # re-exported
from apps.evidence_synth.modes_locate import _run_locate  # re-exported
from apps.evidence_synth.modes_verify import _run_verify  # re-exported
from apps.evidence_synth.modes_notebook import _normalize_sources, _run_notebook  # re-exported
from apps.evidence_synth.modes_matrix import _run_matrix  # re-exported
from apps.evidence_synth.modes_cluster import _run_cluster  # re-exported
from apps.evidence_synth.modes_verdict import _run_verdict  # re-exported
from apps.evidence_synth.modes_cite import _run_cite
# ============================== DISPATCH ===================================
_RUNNERS = {"extract": _run_extract, "locate": _run_locate, "verify": _run_verify,
            "notebook": _run_notebook, "matrix": _run_matrix, "cluster": _run_cluster,
            "verdict": _run_verdict, "cite": _run_cite}  # re-exported

def execute_evidence_synth(p, config, state):
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    for key in ("docs", "sources", "questions"):
        if not isinstance(state.get(key), (dict, list)):
            state[key] = {} if key == "docs" else []
    mode, op = str(p.get("mode") or "extract").strip().lower(), str(p.get("op") or "run").strip().lower()
    caps = _caps(p, config)
    if op not in ("run", "list", "clear"):
        return _fail(mode, op, f"Unknown op: {op}", state)
    if op == "clear":
        return {"success": True, "mode": mode, "op": "clear", "verdict": "cleared", "rows": [],
                "truncated": False, "_state": _empty_state(), "past_action_summary": "evidence_synth: cleared"}
    if mode not in _MODES:
        return _fail(mode, op, f"Unknown mode: {mode} (want {', '.join(_MODES)})", state)
    if op == "list":
        docs = state.get("docs") or {}
        rows = [{"doc_id": k, "chars": len(str(v.get("text", "")))} for k, v in list(docs.items())[:caps["max_rows"]]]
        return {"success": True, "mode": mode, "op": "list", "verdict": f"docs={len(rows)}",
                "rows": rows, "counts": {"docs": len(rows)}, "truncated": False,
                "past_action_summary": "evidence_synth: listed", "_state": state}
    o = _opts(p, config)
    try:
        if mode in ("locate", "verify"):
            docs = dict(state.get("docs") or {})
            res, err = _RUNNERS[mode](p, o, caps, docs)
            if not err:
                state["docs"] = docs
        elif mode in ("notebook", "matrix"):
            res, err = _RUNNERS[mode](p, o, caps, state)
        else:
            res, err = _RUNNERS[mode](p, o, caps)
    except Exception as e:  # noqa: BLE001 - clean failure, never crash the tab
        res, err = None, str(e)
    if err or res is None:
        return _fail(mode, op, err or "unknown error", state)
    res["mode"], res["op"] = mode, op
    res["past_action_summary"] = f"evidence_synth {mode}: {res.get('verdict', '')}"
    new = dict(state)
    new.update({"has_executed": True, "last_mode": mode, "last_op": op, "last_error": "",
                "truncated": bool(res.get("truncated")),
                "last": {k: v for k, v in res.items() if k != "_state"}})
    if mode == "notebook":
        new["sources"] = res.get("sources", [])
    if mode == "matrix":
        new["questions"] = res.get("questions", [])
    res["_state"] = new
    echo = truncate_text(json.dumps({k: new.get(k) for k in (
        "has_executed", "last_mode", "last_op", "last_error", "truncated")}, ensure_ascii=False), max_chars=600)[0]
    res["doc_state"] = echo
    return res
def generate_evidence_synth_interface(p, tab_label=None):
    state = _load_state(p.get(_STATE_KEY))
    if not state and isinstance(p.get("state_json"), str):
        state = _as_obj(p.get("state_json"))[0]
    last = state.get("last") if isinstance(state.get("last"), dict) else {}
    err = state.get("last_error") or ""
    mode = state.get("last_mode") or "extract"
    result = {"success": not err, "error": err} if state.get("has_executed") else None
    request = [f"  Mode: {mode}  Verdict: {_cap(str(last.get('verdict', '')), 100)}"]
    if state.get("truncated"):
        request.append("  ... (truncated)")
    request.append("")
    def success_lines(_res):
        lines = []
        for row in (last.get("rows") or [])[:10]:
            if not isinstance(row, dict):
                continue
            head = (row.get("text") or row.get("passage") or row.get("representative") or
                    row.get("claim") or row.get("label") or row.get("name") or "")
            tag = row.get("why") or row.get("stance_hint") or row.get("verdict") or row.get("method") or row.get("via") or ""
            lines.append(f"  {_cap(str(head), 80)} — {_cap(str(tag), 40)}")
        nxt = _cap(str(last.get("readiness") or ""), 120)
        if nxt:
            lines.append("  " + nxt)
        return lines
    rendered = build_interface(_APP_ID, tab_label, request, result, success_lines, _EMPTY_HINT)
    return truncate_lines(rendered, max_lines=_INTERFACE_LINES)[0]
class EvidenceSynthHandler(AppHandler):
    def generate_interface(self, params, tab_label=None):
        return generate_evidence_synth_interface(params, tab_label=tab_label)
    def execute(self, params):
        agent_id = params.get("agent_id")
        tab_label = params.get("_tab_label") or params.get("tab_label")
        state = _load_state(params.get(_STATE_KEY))
        if not state:
            state = _tab_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
        # Tab state is authoritative. The module _STATE map is only a fallback
        # for tab-less calls: a fresh labeled tab must read empty rather than
        # inherit another tab's agent-scoped global state (issue #240).
        if not state and not tab_label:
            state = _STATE.get(str(agent_id or ""), {})
        result = execute_evidence_synth(params, config=_app_config_from(params, self), state=state)
        new_state = result.get("_state", {})
        _STATE[str(agent_id or "")] = dict(new_state)
        if tab_label:
            # Store the authoritative state as a JSON object (not a hand-truncated
            # JSON string). truncate_text appends a plain marker that makes the
            # payload invalid JSON, so the next execute silently reloads {} and
            # loses the source-of-truth tab (issue #240).
            result["_update_tabs"] = [{"app_id": _APP_ID, "tab_label": tab_label,
                                       "params": {_STATE_KEY: new_state, "agent_id": agent_id}}]
        return result
    def get_action_summary(self, params, result):
        return result.get("past_action_summary") or f"evidence_synth: {result.get('mode', 'extract')}"
