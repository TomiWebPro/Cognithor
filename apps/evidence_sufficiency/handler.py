"""Per-agent tab-state research-loop stop/go gate.

Extension-only: imports are limited to AppHandler + apps._lib.*. It stores a
capped question spec (sub-questions with optional weights) in this app's own tab,
scores a capped claim/evidence set into per-sub-question coverage and a weighted
sufficiency score, and emits the weakest sub-question, capped gaps and a
ready-to-paste next action (query_planner.add / web_search when insufficient,
answer_seed.init + add_claim when sufficient). State is echoed to the same tab
via _update_tabs so it survives the per-turn context rebuild (tab-authoritative
— issue #115; the module-local _STATE map is a fallback only). No filesystem,
network or shell I/O, no code execution and no writes to any other tab. Stdlib
json/re only; no new helper.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "evidence_sufficiency"
_OPS = {"set", "assess", "list", "clear"}
_SUPPORTED = {"supported", "supported_with_caveats"}

_DEFAULT_MIN_SOURCES = 2
_HARD_MIN_SOURCES = 10
_DEFAULT_MAX_SUBQUESTIONS = 8
_HARD_MAX_SUBQUESTIONS = 20
_DEFAULT_MAX_CLAIMS = 80
_HARD_MAX_CLAIMS = 200
_DEFAULT_MAX_GAPS = 12
_HARD_MAX_GAPS = 30
_DEFAULT_MAX_CHARS = 240
_HARD_MAX_CHARS = 500

_MAX_EVIDENCE = 12
_HANDOFF_CHARS = 900
_INTERFACE_LINES = 50
_TOKEN = re.compile(r"[^a-z0-9]+")

_EMPTY_HINT = (
    'Not executed yet. Run execute with {"op":"set","question":"...",'
    '"subquestions_json":"[{\\"id\\":\\"q1\\",\\"text\\":\\"...\\"}]"} '
    'then {"claims_json":"[...]"}.'
)

# Fallback only; tab state (sufficiency_state param / own tab) is authoritative.
_STATE: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _cap_ex(value, max_chars: int):
    text = " ".join(str(value).split())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, bool(tr)


def _cap(value, max_chars: int) -> str:
    return _cap_ex(value, max_chars)[0]


def _norm_id(value, max_chars: int) -> str:
    text = " ".join(str(value or "").split()).casefold()
    return _TOKEN.sub("_", text).strip("_")[:max_chars]


def _parse_cap(value, default: int, lo: int, hi: int):
    if value is None or value == "":
        return default, True
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default, False
    if n < lo or n > hi:
        return default, False
    return n, True


def _parse_threshold(value):
    if value is None or value == "":
        return 0.7, True
    try:
        n = float(value)
    except (TypeError, ValueError):
        return 0.7, False
    if n < 0 or n > 1:
        return 0.7, False
    return n, True


def _as_list(raw):
    """Return (data, error) — accept a native list or a JSON string."""
    if raw is None or raw == "":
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


def _load_specs(state: dict) -> dict:
    specs = state.get("specs")
    return dict(specs) if isinstance(specs, dict) else {}


def _active_spec(state: dict, name: str):
    specs = _load_specs(state)
    key = name or state.get("active") or "default"
    spec = specs.get(key)
    return key, spec if isinstance(spec, dict) else None


def _decode_subquestions(raw, max_subquestions: int, max_chars: int):
    data, err = _as_list(raw)
    if err:
        return [], False, f"subquestions_json {err}"
    truncated = len(data) > max_subquestions
    data = data[:max_subquestions]
    out: list[dict] = []
    for item in data:
        if not isinstance(item, dict):
            return [], False, "each sub-question must be an object"
        sid, _tr = _cap_ex(item.get("id") or f"q{len(out) + 1}", max_chars)
        text, ttr = _cap_ex(item.get("text") or "", max_chars)
        try:
            weight = float(item.get("weight", 1))
        except (TypeError, ValueError):
            return [], False, "sub-question weight must be a number"
        if weight <= 0:
            weight = 1.0
        weight = min(10.0, weight)
        if not sid or not text:
            return [], False, "sub-question id and text are required"
        out.append({"id": sid, "text": text, "weight": weight})
        truncated = truncated or ttr
    if not out:
        return [], False, "at least one sub-question is required"
    return out, truncated, ""


def _handoff(obj: dict):
    text, tr, _total = truncate_text(
        json.dumps(obj, ensure_ascii=False), max_chars=_HANDOFF_CHARS, marker="",
    )
    return text, bool(tr)


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "specs": {}, "active": "", "name": "default", "question": "",
        "subquestions": [], "coverage": [], "score": 0.0, "sufficient": False,
        "weakest": None, "gaps": [],
        "counts": {"subquestions": 0, "covered": 0, "weak": 0, "uncovered": 0,
                   "claims": 0, "sources": 0},
        "next_action": "", "draft_hint": "", "truncated": False,
    }


def _result(state: dict, op: str, error: str = "") -> dict:
    summary = (
        f"evidence_sufficiency: {op} -> score={state.get('score', 0.0):.2f} "
        f"sufficient={'yes' if state.get('sufficient') else 'no'} "
        f"weakest={(state.get('weakest') or {}).get('id', '-') if state.get('weakest') else '-'}"
    )
    if error:
        summary = f"evidence_sufficiency failed: {error}"
    return {
        "success": not error, "op": op, "error": error or None,
        "name": state.get("name", "default"), "coverage": state.get("coverage", []),
        "score": state.get("score", 0.0), "sufficient": bool(state.get("sufficient")),
        "weakest": state.get("weakest"), "gaps": state.get("gaps", []),
        "counts": state.get("counts", {}), "next_action": state.get("next_action", ""),
        "draft_hint": state.get("draft_hint", ""),
        "truncated": bool(state.get("truncated")),
        "past_action_summary": summary, "_state": state,
    }


def _failed(state: dict, op: str, err: str, max_chars: int) -> dict:
    state = dict(state)
    state.update({"has_executed": True, "last_op": op, "last_error": err})
    return _result(state, op, err)


def _assess(params: dict, config: dict, state: dict, caps: dict) -> dict:
    max_chars = caps["max_chars"]
    name, spec = _active_spec(state, str(params.get("name") or ""))
    if spec is None:
        return _failed(state, "assess", "no question spec set; run op=set first", max_chars)

    threshold = caps["threshold"]
    min_sources = caps["min_sources"]
    require_supported = caps["require_supported"]
    max_claims = caps["max_claims"]
    max_gaps = caps["max_gaps"]

    claims_raw, err = _as_list(params.get("claims_json") or [])
    if err:
        return _failed(state, "assess", f"claims_json {err}", max_chars)
    truncated = len(claims_raw) > max_claims
    claims_raw = claims_raw[:max_claims]

    subquestions = spec.get("subquestions") or []
    subq_by_id = {sq["id"]: sq for sq in subquestions}
    agg: dict[str, dict] = {
        sq["id"]: {"claims": 0, "sources": set(), "supported": 0}
        for sq in subquestions
    }
    best_claim = None
    best_rank = (-1, -1)
    for item in claims_raw:
        if not isinstance(item, dict):
            return _failed(state, "assess", "each claim must be an object", max_chars)
        sqid = _norm_id(item.get("subquestion"), max_chars)
        if sqid not in agg:
            continue
        verdict = str(item.get("verdict") or "").strip().casefold()
        evidence_raw = item.get("evidence") or []
        if not isinstance(evidence_raw, list):
            return _failed(state, "assess", "claim evidence must be a list", max_chars)
        if len(evidence_raw) > _MAX_EVIDENCE:
            evidence_raw = evidence_raw[:_MAX_EVIDENCE]
            truncated = True
        sources = []
        stances = []
        for ev in evidence_raw:
            if not isinstance(ev, dict):
                return _failed(state, "assess", "each evidence item must be an object", max_chars)
            src, strn = _cap_ex(ev.get("source") or "", max_chars)
            truncated = truncated or strn
            if src:
                sources.append(src)
                stances.append(str(ev.get("stance") or "supports").strip().casefold())
        bucket = agg[sqid]
        bucket["claims"] += 1
        bucket["sources"].update(sources)
        is_supported = verdict in _SUPPORTED or not require_supported
        if is_supported:
            bucket["supported"] += 1
        rank = (bucket["supported"], len(sources))
        if rank > best_rank:
            best_rank = rank
            best_claim = {
                "claim": _cap(item.get("text") or item.get("claim") or "", max_chars),
                "citations": [
                    {"source": src, "stance": stance}
                    for src, stance in zip(sources, stances)
                ][:_MAX_EVIDENCE],
            }

    coverage: list[dict] = []
    for sq in subquestions:
        bucket = agg[sq["id"]]
        claims_n = bucket["claims"]
        sources_n = len(bucket["sources"])
        supported = bucket["supported"]
        covered = sources_n >= min_sources and supported >= 1
        score = min(1.0, sources_n / min_sources) * (0.5 + 0.5 * supported / max(1, claims_n))
        score = max(0.0, min(1.0, score))
        if claims_n == 0 and sources_n == 0:
            status = "uncovered"
            reason = "no claims"
        elif covered:
            status = "covered"
            reason = f"{sources_n} sources, {supported} supported claim(s)"
        else:
            status = "weak"
            if supported == 0:
                reason = "no supported claims"
            else:
                reason = f"only {sources_n} of {min_sources} required sources"
        coverage.append({
            "id": sq["id"], "text": sq["text"], "claims": claims_n,
            "sources": sources_n, "supported": supported, "verdicts": supported,
            "covered": covered, "status": status, "score": round(score, 4),
            "reason": _cap(reason, max_chars),
        })

    weight_sum = sum(sq["weight"] for sq in subquestions) or 1.0
    score = sum(
        row["score"] * subq_by_id[row["id"]]["weight"] for row in coverage
    ) / weight_sum
    score = max(0.0, min(1.0, score))

    counts = {
        "subquestions": len(coverage),
        "covered": sum(1 for r in coverage if r["status"] == "covered"),
        "weak": sum(1 for r in coverage if r["status"] == "weak"),
        "uncovered": sum(1 for r in coverage if r["status"] == "uncovered"),
        "claims": len(claims_raw),
        "sources": sum(len(agg[sq["id"]]["sources"]) for sq in subquestions),
    }
    sufficient = score >= threshold and counts["uncovered"] == 0

    weakest = None
    if counts["covered"] < len(coverage):
        row = min(enumerate(coverage), key=lambda pair: (pair[1]["score"], pair[0]))[1]
        weakest = {
            "id": row["id"], "text": row["text"],
            "score": row["score"], "reason": row["reason"],
        }

    gaps: list[dict] = []
    for row in coverage:
        if row["status"] == "covered":
            continue
        hint, htr = _handoff({
            "app": "query_planner", "op": "add",
            "params": {"goal": _cap(spec.get("question", ""), max_chars),
                       "query": f"{row['text']} (sub-question {row['id']})"},
            "alt": {"app": "web_search",
                    "params": {"query": _cap(row["text"], max_chars)}},
        })
        truncated = truncated or htr
        gaps.append({
            "subquestion": row["id"], "reason": row["reason"], "hint": hint,
        })
    if len(gaps) > max_gaps:
        gaps = gaps[:max_gaps]
        truncated = True

    if sufficient:
        top_claims = [
            r["claim"] for r in ([best_claim] if best_claim else [])
        ]
        next_action, ntr = _handoff({
            "app": "answer_seed", "op": "init",
            "params": {"question": _cap(spec.get("question", ""), max_chars),
                       "claims": top_claims},
        })
        draft_hint, dtr = _handoff({
            "app": "answer_seed", "op": "add_claim",
            "params": best_claim or {"claim": "", "citations": []},
        })
    else:
        focus = (weakest or {}).get("text") or spec.get("question", "")
        next_action, ntr = _handoff({
            "app": "query_planner", "op": "add",
            "params": {"goal": _cap(spec.get("question", ""), max_chars),
                       "query": _cap(focus, max_chars)},
            "alt": {"app": "web_search", "params": {"query": _cap(focus, max_chars)}},
        })
        draft_hint, dtr = "", False
    truncated = truncated or ntr or dtr

    new_state = dict(state)
    new_state.update({
        "has_executed": True, "last_op": "assess", "last_error": "",
        "name": name, "coverage": coverage, "score": round(score, 4),
        "sufficient": sufficient, "weakest": weakest, "gaps": gaps,
        "counts": counts, "next_action": next_action, "draft_hint": draft_hint,
        "truncated": bool(state.get("truncated")) or truncated,
    })
    return _result(new_state, "assess")


def execute_evidence_sufficiency(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    op = str(params.get("op") or "assess").strip().lower()

    if op not in _OPS:
        return _failed(state, op, f"Unknown op: {op}", _DEFAULT_MAX_CHARS)
    if op == "clear":
        return _result(_empty_state(), "clear")

    threshold, ok1 = _parse_threshold(
        params.get("threshold", config.get("threshold", "0.7"))
    )
    min_sources, ok2 = _parse_cap(
        params.get("min_sources", config.get("min_sources", _DEFAULT_MIN_SOURCES)),
        _DEFAULT_MIN_SOURCES, 1, _HARD_MIN_SOURCES,
    )
    max_subquestions, ok3 = _parse_cap(
        params.get("max_subquestions", config.get("max_subquestions", _DEFAULT_MAX_SUBQUESTIONS)),
        _DEFAULT_MAX_SUBQUESTIONS, 1, _HARD_MAX_SUBQUESTIONS,
    )
    max_claims, ok4 = _parse_cap(
        params.get("max_claims", config.get("max_claims", _DEFAULT_MAX_CLAIMS)),
        _DEFAULT_MAX_CLAIMS, 1, _HARD_MAX_CLAIMS,
    )
    max_gaps, ok5 = _parse_cap(
        params.get("max_gaps", config.get("max_gaps", _DEFAULT_MAX_GAPS)),
        _DEFAULT_MAX_GAPS, 1, _HARD_MAX_GAPS,
    )
    max_chars, ok6 = _parse_cap(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    require_supported = params.get("require_supported", config.get("require_supported", True))
    if isinstance(require_supported, str):
        require_supported = require_supported.strip().lower() not in ("false", "0", "no")
    require_supported = bool(require_supported)

    caps = {
        "threshold": threshold, "min_sources": min_sources,
        "require_supported": require_supported, "max_subquestions": max_subquestions,
        "max_claims": max_claims, "max_gaps": max_gaps, "max_chars": max_chars,
    }
    if not (ok1 and ok2 and ok3 and ok4 and ok5 and ok6):
        return _failed(state, op, "threshold/min_sources/max_subquestions/max_claims/max_gaps/max_chars out of range", max_chars)

    if op == "set":
        question, qtr = _cap_ex(params.get("question") or "", max_chars)
        if not question:
            return _failed(state, op, "question is required for op=set", max_chars)
        subquestions, strn, err = _decode_subquestions(
            params.get("subquestions_json"), max_subquestions, max_chars,
        )
        if err:
            return _failed(state, op, err, max_chars)
        name = _cap(params.get("name") or "default", max_chars)
        specs = _load_specs(state)
        specs[name] = {"question": question, "subquestions": subquestions}
        if len(specs) > max_subquestions:
            specs = dict(list(specs.items())[-max_subquestions:])
        new_state = dict(state)
        new_state.update({
            "has_executed": True, "last_op": "set", "last_error": "",
            "specs": specs, "active": name, "name": name, "question": question,
            "subquestions": subquestions,
            "truncated": bool(state.get("truncated")) or qtr or strn,
        })
        return _result(new_state, "set")

    if op == "list":
        specs = _load_specs(state)
        new_state = dict(state)
        new_state.update({"has_executed": True, "last_op": "list", "last_error": ""})
        result = _result(new_state, "list")
        result["specs"] = [
            {"name": key, "question": (val or {}).get("question", "")}
            for key, val in specs.items()
        ]
        result["active"] = state.get("active", "")
        return result

    return _assess(params, config, state, caps)


def _load_state(raw) -> dict:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                return loaded
        except (ValueError, TypeError):
            pass
    return {}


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
        if isinstance(params, dict) and isinstance(params.get("sufficiency_state"), dict):
            return params["sufficiency_state"]
    return {}


def generate_sufficiency_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = _load_state(params.get("sufficiency_state"))
    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    result = None
    if has_executed:
        result = {"success": not last_error, "error": last_error}

    coverage = state.get("coverage") if isinstance(state.get("coverage"), list) else []
    counts = state.get("counts") or {}
    weakest = state.get("weakest") or {}
    question = _cap(state.get("question") or "", _DEFAULT_MAX_CHARS)
    request_lines = [
        f"  Question: {question or '(none set)'}",
        f"  Score: {state.get('score', 0.0):.2f}  "
        f"Sufficient: {'yes' if state.get('sufficient') else 'no'}  "
        f"Covered: {counts.get('covered', 0)}/{counts.get('subquestions', 0)}  "
        f"Weakest: {weakest.get('id', '-')}",
    ]
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(_res: dict):
        lines: list[str] = []
        for row in coverage[:20]:
            if not isinstance(row, dict):
                continue
            lines.append(
                f"  {row.get('status', '')} {row.get('id', '')} {row.get('text', '')} "
                f"— {row.get('reason', '')}"
            )
        handoff = state.get("next_action") or ""
        if handoff:
            lines.append("  Next: " + _cap(handoff, 360))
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


class EvidenceSufficiencyHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_sufficiency_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = _load_state(params.get("sufficiency_state"))
        if not state:
            state = _tab_state(
                getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""),
            )
        if not state:
            state = _STATE.get(key, {})

        result = execute_evidence_sufficiency(params, config=config, state=state)
        new_state = result.pop("_state", {})
        _STATE[key] = dict(new_state)

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "sufficiency_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"evidence_sufficiency: {result.get('op', 'assess')}"
        )
