"""Deterministic, offline source-bias / conflict-of-interest appraiser.

Extension-only: imports are limited to AppHandler + apps._lib.*. Given a capped
doc registry (add_doc caches bounded cleaned text per doc_id, or docs_json
supplies it inline) plus optional declared org/url, it runs fixed, documented,
case-insensitive signal tables for source type, COI/disclosure and promotional
language, then emits capped credibility/caveat rows, tier counts, a
single-vendor-corroboration flag and ready-to-paste handoff params.

State (the doc registry + last report) lives in this app's own tab via
_update_tabs (tab-authoritative — issue #115); the module-local _STATE map is a
fallback only; ``state_json`` is an explicit seed/transplant for self-tab
read-back (fetch_queue pattern). No filesystem, network or shell I/O, no code
execution and no writes to another tab: handoffs carry params only, never run
another app (so no fetch_url-style destination guard applies). Stdlib
json/re/collections/urllib.parse only; no new helper needed (reuses
interface/output).
"""
from __future__ import annotations

import json
import re
import urllib.parse
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "source_appraisal"
_OPS = {"appraise", "add_doc", "list_docs", "get", "clear"}

_DEFAULT_PROMO = 6.0
_HARD_MAX_PROMO = 100.0
_DEFAULT_MAX_DOCS = 12
_HARD_MAX_DOCS = 30
_DEFAULT_MAX_ROWS = 12
_HARD_MAX_ROWS = 40
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_CHARS = 500

_INPUT_DOC_CAP = 60           # hard cap on supplied docs before slicing
_MAX_DOCS_STATE = 30          # hard cap on cached docs
_MAX_STATE_CHARS = 5000       # cap on the emitted state_json registry
_HANDOFF_CHARS = 1400         # cap on each emitted params JSON
_ID_CAP = 80
_TEXT_CAP = 6000              # cap on stored/appraised doc text
_INTERFACE_LINES = 50

_HIGH_TIERS = {"independent_primary", "institutional"}
_LOW_TIERS = {"promotional", "unknown"}
_TIERS = ("independent_primary", "institutional", "commercial", "promotional", "unknown")

# Fixed, case-insensitive, word-boundary signal tables (deterministic).
_TYPE_SIGNALS = {
    "peer_reviewed": ("doi", "journal", "abstract", "methods", "et al"),
    "institutional": ("official statistics", "published by"),
    "vendor_product": ("pricing", "our product", "sign up", "buy", "request a demo"),
    "press_release": ("press release", "for immediate release", "media contact"),
    "blog_forum": ("posted by", "comment", "reddit"),
    "news": ("according to", "reported by"),
}
_COI_SIGNALS = (
    "sponsored by", "funded by", "conflict of interest", "affiliate",
    "paid for by", "disclosure", "in partnership with",
)
_PROMO_SIGNALS = (
    "best", "leading", "revolutionary", "world-class", "unbeatable",
    "cutting-edge", "buy now", "get started", "contact us", "act now",
)
_WS_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[A-Za-z0-9]+")

_EMPTY_HINT = (
    'Not executed yet. Run execute with {"docs_json":['
    '{"doc_id":"d1","text":"...","org":"Example","url":"https://ex.org/a"}]}.'
)

# Fallback only; tab state (appraisal_state param / own tab) is authoritative.
_STATE: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _cap_ex(value, max_chars: int):
    text = _WS_RE.sub(" ", str(value if value is not None else "").strip())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, bool(tr)


def _cap(value, max_chars: int) -> str:
    return _cap_ex(value, max_chars)[0]


def _parse_int(value, default: int, lo: int, hi: int):
    if value is None or value == "":
        return default, True
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default, False
    if n < lo or n > hi:
        return default, False
    return n, True


def _parse_float(value, default: float, lo: float, hi: float):
    if value is None or value == "":
        return default, True
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default, False
    if f != f or f < lo or f > hi:  # NaN guard
        return default, False
    return f, True


def _as_list(raw):
    """Return (data, error) — accept a native list or a JSON string."""
    if raw in (None, ""):
        return [], ""
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return [], "value must be a valid JSON list"
    if not isinstance(data, list):
        return [], "value must be a JSON list"
    return data, ""


def _as_obj(raw):
    """Return (data, error) — accept a native dict or a JSON string."""
    if raw in (None, ""):
        return {}, ""
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return {}, "value must be a valid JSON object"
    if not isinstance(data, dict):
        return {}, "value must be a JSON object"
    return data, ""


def _matches(text: str, phrases) -> list[str]:
    low = text.lower()
    found: list[str] = []
    for phrase in phrases:
        pat = r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])"
        if re.search(pat, low) and phrase not in found:
            found.append(phrase)
    return found


def _norm_org(value) -> str:
    text = _WS_RE.sub(" ", str(value or "").strip().lower())
    return text.strip(" \t-_.,;:/\\|")


def _registrable_domain(url) -> str:
    try:
        host = (urllib.parse.urlsplit(str(url or "").strip()).hostname or "").lower().rstrip(".")
    except (ValueError, TypeError):
        return ""
    parts = [p for p in host.split(".") if p]
    if len(parts) < 2:
        return ""
    return ".".join(parts[-2:])


def _word_count(text: str) -> int:
    return len(_WORD_RE.findall(text))


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "docs": {}, "count": 0, "appraisals": {}, "tier_counts": {},
        "low_credibility": [], "single_vendor_corroboration": False,
        "independent_sources": 0, "results": [], "verdict_hint": "",
        "answer_hint": "", "search_hint": "", "truncated": False,
        "promo_threshold": _DEFAULT_PROMO,
    }


def _registry(state: dict):
    docs = list((state.get("docs") or {}).items())[:_MAX_DOCS_STATE]
    obj = {"docs": dict(docs), "count": len(docs)}
    text, tr, _total = truncate_text(
        json.dumps(obj, ensure_ascii=False), max_chars=_MAX_STATE_CHARS, marker="",
    )
    return text, bool(tr)


def _result(state: dict, op: str, error: str = "") -> dict:
    low = state.get("low_credibility") or []
    summary = (
        f"source_appraisal: {op} -> docs={state.get('doc_count', state.get('count', 0))} "
        f"low={len(low)} single_vendor="
        f"{'yes' if state.get('single_vendor_corroboration') else 'no'}"
    )
    if error:
        summary = f"source_appraisal failed: {error}"
    state_json, state_tr = _registry(state)
    truncated = bool(state.get("truncated")) or state_tr
    return {
        "success": not error, "op": op, "error": error or None,
        "doc_count": state.get("doc_count", state.get("count", 0)),
        "tier_counts": state.get("tier_counts") or {},
        "results": state.get("results") or [],
        "low_credibility": low,
        "single_vendor_corroboration": bool(state.get("single_vendor_corroboration", False)),
        "independent_sources": state.get("independent_sources", 0),
        "verdict_hint": state.get("verdict_hint", ""),
        "answer_hint": state.get("answer_hint", ""),
        "search_hint": state.get("search_hint", ""),
        "truncated": truncated,
        "state_json": state_json,
        "past_action_summary": summary, "_state": state,
    }


def _failed(state: dict, op: str, err: str) -> dict:
    fresh = _empty_state()
    fresh.update({
        "has_executed": True, "last_op": op, "last_error": err,
        "docs": dict((state.get("docs") or {})),
        "count": len(state.get("docs") or {}),
    })
    return _result(fresh, op, err)


def _handoff(obj, max_chars: int = _HANDOFF_CHARS):
    text, tr, _total = truncate_text(
        json.dumps(obj, ensure_ascii=False), max_chars=max_chars, marker="",
    )
    return text, bool(tr)


def _appraise_doc(doc: dict, caps: dict, promo_threshold: float):
    max_chars = caps["max_chars"]
    text = doc["text"]
    type_counts = {}
    type_signals = []
    for stype, phrases in _TYPE_SIGNALS.items():
        hits = _matches(text, phrases)
        if stype == "institutional" and _registrable_domain(doc["url"]).split(".")[-1] in ("gov", "edu"):
            hits = list(hits) + ["domain:.gov/.edu"]
        if hits:
            type_counts[stype] = len(hits)
            type_signals.append(f"{stype}:{','.join(hits)}")
    if type_counts:
        source_type = sorted(type_counts, key=lambda k: (-type_counts[k], list(_TYPE_SIGNALS).index(k)))[0]
    else:
        source_type = "unknown"

    coi_signals = _matches(text, _COI_SIGNALS)
    promo_hits = _matches(text, _PROMO_SIGNALS)
    promo_raw = len(promo_hits) * 1000.0 / max(_word_count(text), 1)
    promo_density = round(promo_raw, 2)
    promo_flag = promo_raw >= promo_threshold

    if source_type == "peer_reviewed" and not coi_signals and not promo_flag:
        tier = "independent_primary"
    elif source_type == "institutional" and not coi_signals and not promo_flag:
        tier = "institutional"
    elif (source_type in ("vendor_product", "press_release")) and promo_flag:
        tier = "promotional"
    elif coi_signals:
        tier = "institutional" if (source_type == "institutional" and not promo_flag) else "commercial"
    else:
        tier = "unknown"

    independence = tier in _HIGH_TIERS and not coi_signals

    caveats: list[str] = []
    if coi_signals:
        caveats.append("COI: " + ", ".join(coi_signals))
    if promo_flag:
        caveats.append(f"promotional language density {promo_density}/1000w >= {promo_threshold}")
    if tier == "unknown":
        caveats.append("source type not classified — no high tier inferred")
    caveats = [_cap(c, max_chars) for c in caveats][:4]
    reason = _cap("; ".join(caveats) if caveats else
                  ("tier from matched type signals; no adverse signals" if tier in _HIGH_TIERS
                   else "limited signals; treat with caution"), max_chars)

    row = {
        "doc_id": _cap(doc["doc_id"], _ID_CAP),
        "source_type": source_type,
        "coi_signals": [_cap(s, max_chars) for s in coi_signals][:6],
        "type_signals": [_cap(s, max_chars) for s in type_signals][:6],
        "promo_density": promo_density,
        "credibility": tier,
        "independence": independence,
        "caveats": caveats,
        "reason": reason,
        "promo_flag": promo_flag,
    }
    return row


def _collect_docs(params: dict, state: dict, caps: dict):
    """Return (docs, truncated, error). Inline docs_json wins; then single text; then registry."""
    max_docs = caps["max_docs"]
    max_chars = caps["max_chars"]
    truncated = False

    if params.get("docs_json") not in (None, ""):
        raw, err = _as_list(params.get("docs_json"))
        if err:
            return [], False, f"docs_json {err}"
        if len(raw) > _INPUT_DOC_CAP:
            raw, truncated = raw[:_INPUT_DOC_CAP], True
        docs = []
        for idx, item in enumerate(raw):
            if not isinstance(item, dict):
                continue
            text, ttr = _cap_ex(item.get("text") or "", _TEXT_CAP)
            truncated = truncated or ttr
            if not text:
                continue
            docs.append({
                "doc_id": _cap(item.get("doc_id") or f"d{idx + 1}", _ID_CAP) or f"d{idx + 1}",
                "text": text,
                "title": _cap(item.get("title") or "", max_chars),
                "url": _cap(item.get("url") or "", 400),
                "org": _cap(item.get("org") or "", max_chars),
            })
        if not docs:
            return [], truncated, "docs_json has no docs with text"
        return docs[:max_docs], truncated or len(docs) > max_docs, ""

    if params.get("text"):
        text, ttr = _cap_ex(params.get("text") or "", _TEXT_CAP)
        truncated = ttr
        if not text:
            return [], truncated, "text must not be empty"
        return [{
            "doc_id": _cap(params.get("doc_id") or "d1", _ID_CAP) or "d1",
            "text": text,
            "title": _cap(params.get("title") or "", max_chars),
            "url": _cap(params.get("url") or "", 400),
            "org": _cap(params.get("org") or "", max_chars),
        }], truncated, ""

    cached = list((state.get("docs") or {}).values())[:max_docs]
    if not cached:
        return [], truncated, "no docs to appraise — provide docs_json or add_doc first"
    return cached[:max_docs], truncated or len((state.get("docs") or {})) > max_docs, ""


def _execute_appraise(params: dict, config: dict, state: dict, caps: dict, promo_threshold: float) -> dict:
    docs, inp_tr, err = _collect_docs(params, state, caps)
    if err:
        return _failed(state, "appraise", err)
    max_rows = caps["max_rows"]
    max_chars = caps["max_chars"]

    rows = [_appraise_doc(doc, caps, promo_threshold) for doc in docs]
    tier_counts = {t: sum(1 for r in rows if r["credibility"] == t) for t in _TIERS}
    low = [r["doc_id"] for r in rows if r["credibility"] in _LOW_TIERS]
    independent = sum(1 for r in rows if r["credibility"] in _HIGH_TIERS and r["independence"])

    # Single-vendor corroboration: >1 doc and all declared orgs normalize to one
    # nonempty org (or one registrable domain when only URLs are given). Docs
    # with no org/domain are ignored for the check, never assumed independent.
    orgs = []
    for doc in docs:
        key = _norm_org(doc.get("org"))
        if not key:
            key = _registrable_domain(doc.get("url"))
        if key:
            orgs.append(key)
    single_vendor = len(docs) > 1 and len(orgs) > 1 and len(set(orgs)) == 1

    verdict_rows = [
        {
            "claim": f"supported by {r['doc_id']} ({r['source_type']})",
            "evidence": r["doc_id"],
            "confidence": "low" if r["credibility"] in _LOW_TIERS else "medium",
            "caveat": r["reason"],
        }
        for r in rows if r["credibility"] in _LOW_TIERS
    ] or [{
        "claim": "sources appraised",
        "evidence": [r["doc_id"] for r in rows],
        "confidence": "medium",
        "note": "no low-credibility source in this batch; weigh per-row caveats",
    }]
    verdict_hint, tr1 = _handoff({
        "app": "claim_verdict", "params": {"action": "weigh", "evidence": verdict_rows},
    })
    answer_hint, tr2 = _handoff({
        "app": "answer_draft",
        "params": {
            "guidance": "attribute or hedge claims resting on promotional/COI sources",
            "low_credibility": low[:max_rows],
            "single_vendor_corroboration": single_vendor,
        },
    })
    search_hint = ""
    tr3 = False
    if independent == 0:
        search_hint, tr3 = _handoff({
            "app": "web_search",
            "params": {"query": "independent primary sources corroboration"},
            "alt": {"app": "query_planner", "params": {"action": "add_query", "query": "independent corroboration"}},
            "note": "no independent high-credibility source — find corroboration before answering",
        })

    new_state = dict(state)
    appraisals = dict(state.get("appraisals") or {})
    for row in rows[:max_rows]:
        appraisals[row["doc_id"]] = row
    new_state.update({
        "has_executed": True, "last_op": "appraise", "last_error": "",
        "doc_count": len(rows), "results": rows[:max_rows],
        "appraisals": appraisals, "tier_counts": tier_counts,
        "low_credibility": low[:max_rows],
        "single_vendor_corroboration": single_vendor,
        "independent_sources": independent,
        "verdict_hint": verdict_hint, "answer_hint": answer_hint,
        "search_hint": search_hint,
        "truncated": bool(state.get("truncated")) or inp_tr or tr1 or tr2 or tr3 or len(rows) > max_rows,
        "promo_threshold": promo_threshold,
    })
    return _result(new_state, "appraise")


def execute_source_appraisal(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    op = str(params.get("op") or "appraise").strip().lower()

    if op not in _OPS:
        return _failed(state, op, f"Unknown op: {op}")

    promo_threshold, ok1 = _parse_float(
        params.get("promo_threshold", config.get("promo_threshold", _DEFAULT_PROMO)),
        _DEFAULT_PROMO, 0.0, _HARD_MAX_PROMO,
    )
    max_docs, ok2 = _parse_int(
        params.get("max_docs", config.get("max_docs", _DEFAULT_MAX_DOCS)),
        _DEFAULT_MAX_DOCS, 1, _HARD_MAX_DOCS,
    )
    max_rows, ok3 = _parse_int(
        params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
        _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS,
    )
    max_chars, ok4 = _parse_int(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    if not (ok1 and ok2 and ok3 and ok4):
        return _failed(state, op, "promo_threshold/max_docs/max_rows/max_chars out of range")
    caps = {"max_docs": max_docs, "max_rows": max_rows, "max_chars": max_chars}

    if params.get("state_json") not in (None, ""):
        seeded, err = _as_obj(params.get("state_json"))
        if err:
            return _failed(state, op, f"state_json {err}")
        state = seeded

    docs = dict((state.get("docs") or {}))

    if op == "clear":
        return _result(_empty_state(), "clear")

    if op == "list_docs":
        listed = [{"doc_id": k, "title": v.get("title", ""), "url": v.get("url", ""),
                   "org": v.get("org", "")} for k, v in list(docs.items())[:max_rows]]
        result = _result(state, "list_docs")
        result["docs"] = listed
        return result

    if op == "add_doc":
        doc_id = _cap(params.get("doc_id") or "", _ID_CAP)
        if not doc_id:
            return _failed(state, op, "doc_id required for add_doc")
        text, ttr = _cap_ex(params.get("text") or "", _TEXT_CAP)
        if not text:
            return _failed(state, op, "text must not be empty for add_doc")
        if doc_id not in docs and len(docs) >= min(max_docs, _MAX_DOCS_STATE):
            return _failed(state, op, "doc registry is full (max_docs)")
        docs[doc_id] = {
            "text": text,
            "title": _cap(params.get("title") or "", max_chars),
            "url": _cap(params.get("url") or "", 400),
            "org": _cap(params.get("org") or "", max_chars),
        }
        new_state = dict(state)
        new_state.update({
            "has_executed": True, "last_op": "add_doc", "last_error": "",
            "docs": docs, "count": len(docs), "doc_count": len(docs),
            "results": [], "tier_counts": {}, "low_credibility": [],
            "single_vendor_corroboration": False, "independent_sources": 0,
            "verdict_hint": "", "answer_hint": "", "search_hint": "",
            "truncated": bool(state.get("truncated")) or ttr,
        })
        return _result(new_state, "add_doc")

    if op == "get":
        doc_id = _cap(params.get("doc_id") or "", _ID_CAP)
        if not doc_id:
            return _failed(state, op, "doc_id required for get")
        row = (state.get("appraisals") or {}).get(doc_id)
        result = _result(state, "get")
        result["doc_id"] = doc_id
        result["appraisal"] = row or {}
        if not row:
            result["error"] = f"no appraisal cached for {doc_id}"
            result["success"] = False
        return result

    return _execute_appraise(params, config, state, caps, promo_threshold)


# #159 stand-in: gate lands apps/_lib/state.py::row_get; drop local copy.
def _row_get(row, key: str, default=None):
    try:
        return row[key]
    except (TypeError, KeyError, IndexError):
        try:
            return row.get(key, default)
        except AttributeError:
            return default


def _tab_state(ctx, agent_id, tab_label) -> dict:
    """Read this app's own tab state back through the injected context (read-only)."""
    if not agent_id:
        return {}
    mgr = getattr(ctx, "_agent_app_mgr", None)
    rows = None
    finder = getattr(mgr, "list_open_apps", None)
    if callable(finder):
        try:
            rows = finder(agent_id)
        except Exception:
            rows = None
    if rows is None:
        query = getattr(getattr(mgr, "_svc", None), "query", None)
        if callable(query):
            try:
                rows = query(
                    "SELECT app_id, tab_label, params FROM agent_open_apps "
                    "WHERE agent_id = ? ORDER BY opened_at LIMIT ?",
                    (agent_id, 40),
                )
            except Exception:
                rows = None
    for row in (rows or []):
        try:
            app_id = str(_row_get(row, "app_id", "") or "")
            label = str(_row_get(row, "tab_label", "") or "")
            raw = _row_get(row, "params", None)
            params = json.loads(raw) if raw else {}
        except Exception:
            continue
        if app_id != _APP_ID:
            continue
        if tab_label and label and label != tab_label:
            continue
        if isinstance(params, dict) and isinstance(params.get("appraisal_state"), dict):
            return params["appraisal_state"]
    return {}


def generate_source_appraisal_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = params.get("appraisal_state")
    if not isinstance(state, dict):
        state = params.get("state_json")
    if isinstance(state, str) and state.strip():
        state, _err = _as_obj(state)
    if not isinstance(state, dict):
        state = {}
    last_error = state.get("last_error") or ""
    has_executed = bool(state.get("has_executed"))
    result = {"success": not last_error, "error": last_error} if has_executed else None

    request_lines = [
        f"  Docs: {state.get('doc_count', state.get('count', 0))}  "
        f"High: {sum(1 for r in (state.get('results') or []) if r.get('credibility') in _HIGH_TIERS)}  "
        f"Low: {len(state.get('low_credibility') or [])}  "
        f"Independent: {state.get('independent_sources', 0)}  "
        f"Single-vendor: {'yes' if state.get('single_vendor_corroboration') else 'no'}",
    ]
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(_res: dict):
        lines: list[str] = []
        for row in (state.get("results") or [])[:12]:
            lines.append(
                f"  {_cap(row.get('doc_id', ''), _ID_CAP)} "
                f"{row.get('credibility', '')} ({row.get('source_type', '')}) "
                f"promo={row.get('promo_density', 0)} "
                f"{_cap(row.get('reason', ''), 120)}"
            )
        low = state.get("low_credibility") or []
        if low:
            lines.append("  Low: " + _cap(", ".join(low[:8]), 260))
        hint = state.get("answer_hint") or state.get("verdict_hint") or state.get("search_hint")
        if hint:
            lines.append("  Next: " + _cap(hint, 360))
        elif not state.get("results"):
            lines.append("  No appraisal yet.")
        return lines

    rendered = build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT,
    )
    out, _tr, _l, _c = truncate_lines(rendered, max_lines=_INTERFACE_LINES)
    return out


def _app_config_from(params: dict, handler: Optional[AppHandler] = None) -> dict:
    config = params.get("_app_config")
    if isinstance(config, dict):
        return config
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


class SourceAppraisalHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_source_appraisal_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("appraisal_state")
        if not isinstance(state, dict):
            state = _tab_state(
                getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""),
            )
        if not state:
            state = _STATE.get(key, {})

        result = execute_source_appraisal(params, config=config, state=state)
        new_state = result.pop("_state", {})
        _STATE[key] = dict(new_state)

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "appraisal_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"source_appraisal: {result.get('op', 'appraise')}"
        )
