from __future__ import annotations

from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "claim_verdict"
_OPS = {"set", "evaluate", "list", "get", "clear"}
_STANCES = {"supports", "contradicts", "neutral"}

_DEFAULT_MAX_EVIDENCE = 10
_MAX_MAX_EVIDENCE = 30
_DEFAULT_MIN_EVIDENCE = 2
_MAX_MIN_EVIDENCE = 10
_DEFAULT_SUPPORT_THRESHOLD = 0.15
_DEFAULT_MAX_CHARS = 300
_MAX_MAX_CHARS = 1000
_MAX_VERDICTS = 30
_NAME_CHARS = 60
_CLAIM_CHARS = 400
_RATIONALE_CHARS = 500
_INTERFACE_LINES = 50
_VERDICT_LINES = 25

# Per-agent canonical verdict state. The harness rebuilds the action dict on
# every execute (both simulator and AgentRunner), so stored tab params are NOT
# fed back into execute() — they are only rendered by generate_interface().
# Keep the canonical state here, keyed by agent_id, and echo it to _update_tabs
# so a human/agent can observe it in the tab (the evidence_matrix pattern).
# An explicit `verdicts` param always wins (lets a human seed/transplant state).
_VERDICTS: dict[str, dict] = {}


def _verdict_key(agent_id) -> str:
    return str(agent_id or "")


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
    if f != f:  # NaN
        f = default
    return max(lo, min(hi, f))


def _cap(value, limit: int) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())[:limit]


def _norm_name(value) -> str:
    return " ".join(str(value or "").casefold().split())


def _truncate(value, limit: int) -> str:
    text, _tr, _n = truncate_text(value, max_chars=limit, marker="")
    return " ".join(str(text).split())


def _normalize_evidence(raw, max_chars: int):
    """Return (rows, error). Reject bad stance/confidence with a clean error."""
    if not isinstance(raw, list):
        return [], "evidence must be a list"
    rows: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        stance = str(item.get("stance") or "").strip().lower()
        if stance not in _STANCES:
            return [], f"invalid stance {stance!r} (want supports|contradicts|neutral)"
        conf_raw = item.get("confidence", 0.5 if stance == "neutral" else None)
        if conf_raw is None:
            return [], "confidence is required for each evidence item"
        try:
            conf = float(conf_raw)
        except (TypeError, ValueError):
            return [], f"invalid confidence {conf_raw!r} (want number 0..1)"
        if conf != conf:
            return [], f"invalid confidence {conf_raw!r} (want number 0..1)"
        rows.append({
            "text": _truncate(item.get("text"), max_chars),
            "source": _truncate(item.get("source"), max_chars),
            "stance": stance,
            "confidence": round(_coerce_float(conf, 0.5, 0.0, 1.0), 3),
        })
    if not rows:
        return [], "evidence list is empty"
    return rows, ""


def _normalize_verdicts(raw, max_evidence: int, max_chars: int) -> dict:
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    for key, val in raw.items():
        if not isinstance(val, dict):
            continue
        rows, err = _normalize_evidence(val.get("evidence"), max_chars)
        if err:
            rows = []
        name = str(key)
        out[_norm_name(name)] = {
            "name": _cap(name, _NAME_CHARS),
            "claim": _cap(val.get("claim"), _CLAIM_CHARS),
            "evidence": rows[:max_evidence],
            "min_evidence": _coerce_int(val.get("min_evidence"), _DEFAULT_MIN_EVIDENCE, 1, _MAX_MIN_EVIDENCE),
            "support_threshold": _coerce_float(val.get("support_threshold"), _DEFAULT_SUPPORT_THRESHOLD, 0.0, 1.0),
            "verdict": str(val.get("verdict") or ""),
            "confidence": _coerce_float(val.get("confidence"), 0.0, 0.0, 1.0),
            "ready": bool(val.get("ready", False)),
        }
        if len(out) >= _MAX_VERDICTS:
            break
    return out


def _evaluate(entry: dict, max_chars: int) -> dict:
    """Compute a deterministic verdict over one stored verdict entry."""
    evidence = entry.get("evidence", [])
    supports = [e for e in evidence if e["stance"] == "supports"]
    contradicts = [e for e in evidence if e["stance"] == "contradicts"]
    directional_count = len(supports) + len(contradicts)
    sup = round(sum(e["confidence"] for e in supports), 6)
    con = round(sum(e["confidence"] for e in contradicts), 6)

    base = {
        "name": entry.get("name", ""),
        "claim": entry.get("claim", ""),
        "evidence_count": len(evidence),
        "min_evidence": entry.get("min_evidence", _DEFAULT_MIN_EVIDENCE),
    }

    if directional_count == 0:
        base.update({
            "verdict": "uncertain", "confidence": 0.0, "ready": False,
            "reason": "no_directional_evidence", "margin": 0.0,
            "rationale": "0 support(s), 0 contradict(s); no directional evidence; margin=0.00",
            "citations": [],
        })
        return base

    confidence = round((sup + con) / directional_count, 3)
    total_weight = sup + con
    margin = round((sup - con) / total_weight, 6) if total_weight > 0 else 0.0
    threshold = entry.get("support_threshold", _DEFAULT_SUPPORT_THRESHOLD)

    if directional_count < entry.get("min_evidence", _DEFAULT_MIN_EVIDENCE):
        verdict, reason, ready = "uncertain", "insufficient_evidence", False
    elif margin >= threshold:
        verdict, reason, ready = "supported", "margin", True
    elif margin <= -threshold:
        verdict, reason, ready = "refuted", "margin", True
    else:
        verdict, reason, ready = "uncertain", "margin_too_small", False

    def strongest(rows):
        return max(rows, key=lambda e: e["confidence"]) if rows else None

    top_sup = strongest(supports)
    top_con = strongest(contradicts)
    citations = []
    if top_sup:
        citations.append({"source": top_sup["source"], "stance": "supports", "confidence": top_sup["confidence"], "text": top_sup["text"]})
    if top_con:
        citations.append({"source": top_con["source"], "stance": "contradicts", "confidence": top_con["confidence"], "text": top_con["text"]})

    rationale = f"{len(supports)} support(s), {len(contradicts)} contradict(s)"
    if top_sup:
        rationale += f'; top support "{_truncate(top_sup["text"], max_chars)}" [{top_sup["source"] or "-"}]'
    if top_con:
        rationale += f'; top contradict "{_truncate(top_con["text"], max_chars)}" [{top_con["source"] or "-"}]'
    rationale += f"; margin={margin:+.2f}"
    rationale = _truncate(rationale, _RATIONALE_CHARS)

    base.update({
        "verdict": verdict, "confidence": confidence, "ready": ready,
        "reason": reason, "margin": round(margin, 3),
        "rationale": rationale, "citations": citations,
    })
    return base


def execute_claim_verdict(params: dict, config: Optional[dict] = None, state: Optional[dict] = None) -> dict:
    config = config if isinstance(config, dict) else {}
    state = state if isinstance(state, dict) else {}
    verdicts = _normalize_verdicts(
        state.get("verdicts") if not isinstance(params.get("verdicts"), dict) else params["verdicts"],
        _coerce_int(params.get("max_evidence", config.get("max_evidence", _DEFAULT_MAX_EVIDENCE)), _DEFAULT_MAX_EVIDENCE, 1, _MAX_MAX_EVIDENCE),
        _coerce_int(params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)), _DEFAULT_MAX_CHARS, 1, _MAX_MAX_CHARS),
    )
    last = dict(state.get("last") or {})

    op = str(params.get("op") or "evaluate").strip().lower()
    name = _cap(params.get("name"), _NAME_CHARS)
    key = _norm_name(name)
    max_evidence = _coerce_int(
        params.get("max_evidence", config.get("max_evidence", _DEFAULT_MAX_EVIDENCE)),
        _DEFAULT_MAX_EVIDENCE, 1, _MAX_MAX_EVIDENCE,
    )
    max_chars = _coerce_int(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _MAX_MAX_CHARS,
    )
    min_evidence = _coerce_int(
        params.get("min_evidence", config.get("min_evidence", _DEFAULT_MIN_EVIDENCE)),
        _DEFAULT_MIN_EVIDENCE, 1, _MAX_MIN_EVIDENCE,
    )
    support_threshold = _coerce_float(
        params.get("support_threshold", config.get("support_threshold", _DEFAULT_SUPPORT_THRESHOLD)),
        _DEFAULT_SUPPORT_THRESHOLD, 0.0, 1.0,
    )
    original = {k: dict(v) for k, v in verdicts.items()}
    original_last = dict(last)
    error = ""
    evaluated: dict = {}

    if op not in _OPS:
        error = f"Unknown op: {op}"
    elif op == "set":
        if not name:
            error = "name is required for op=set"
        else:
            claim = _cap(params.get("claim"), _CLAIM_CHARS)
            if not claim:
                error = "claim is required for op=set"
            else:
                rows, ev_err = _normalize_evidence(params.get("evidence"), max_chars)
                if ev_err:
                    error = ev_err
                else:
                    truncated = len(rows) > max_evidence
                    verdicts[key] = {
                        "name": name,
                        "claim": claim,
                        "evidence": rows[:max_evidence],
                        "min_evidence": min_evidence,
                        "support_threshold": support_threshold,
                        "verdict": "",
                        "confidence": 0.0,
                        "ready": False,
                    }
                    if len(verdicts) > _MAX_VERDICTS:
                        # bounded: drop the oldest entry
                        verdicts.pop(next(iter(verdicts)))
    elif op == "evaluate":
        if not name:
            error = "name is required for op=evaluate"
        elif key not in verdicts:
            error = f"unknown verdict: {name}"
        else:
            evaluated = _evaluate(verdicts[key], max_chars)
            evaluated["op"] = "evaluate"
            verdicts[key]["verdict"] = evaluated["verdict"]
            verdicts[key]["confidence"] = evaluated["confidence"]
            verdicts[key]["ready"] = evaluated["ready"]
            last = evaluated
    elif op == "get":
        if not name:
            error = "name is required for op=get"
        elif key not in verdicts:
            error = f"unknown verdict: {name}"
        else:
            evaluated = _evaluate(verdicts[key], max_chars)
            evaluated["op"] = "get"
            verdicts[key]["verdict"] = evaluated["verdict"]
            verdicts[key]["confidence"] = evaluated["confidence"]
            verdicts[key]["ready"] = evaluated["ready"]
    elif op == "list":
        pass  # no mutation
    elif op == "clear":
        if name:
            if key not in verdicts:
                error = f"unknown verdict: {name}"
            else:
                verdicts.pop(key)
                if last.get("name", "").casefold() == name.casefold():
                    last = {}
        else:
            verdicts = {}
            last = {}

    if error:
        verdicts, last = original, original_last

    verdict_rows = [
        {
            "name": v["name"],
            "claim": v["claim"],
            "verdict": v.get("verdict", ""),
            "confidence": v.get("confidence", 0.0),
        }
        for v in list(verdicts.values())[:_MAX_VERDICTS]
    ]

    total_items = sum(len(v["evidence"]) for v in verdicts.values())
    truncated = op == "set" and len(_normalize_evidence(params.get("evidence"), max_chars)[0]) > max_evidence

    result = {
        "success": not error,
        "op": op,
        "name": name,
        "verdicts": verdict_rows,
        "verdict_count": len(verdict_rows),
        "evidence_count": total_items,
        "truncated": truncated,
    }
    if evaluated:
        result.update({
            "verdict": evaluated.get("verdict", "uncertain"),
            "confidence": evaluated.get("confidence", 0.0),
            "rationale": evaluated.get("rationale", ""),
            "citations": evaluated.get("citations", []),
            "ready": bool(evaluated.get("ready", False)),
            "reason": evaluated.get("reason", ""),
            "margin": evaluated.get("margin", 0.0),
        })
    if op == "evaluate" and not error:
        result["past_action_summary"] = (
            f"claim_verdict: {evaluated.get('name', name)} -> {evaluated.get('verdict')} "
            f"conf={evaluated.get('confidence', 0.0):.2f}"
        )
    else:
        result["past_action_summary"] = (
            f"claim_verdict: {op} -> verdicts={len(verdicts)}"
            + (f" (error: {error})" if error else "")
        )
    if error:
        result["error"] = error
    result["_state"] = {"verdicts": verdicts, "last": last}
    return result


def _cap_lines(lines: list[str], limit: int = _INTERFACE_LINES) -> str:
    out, _tr, _ln, _ch = truncate_lines("\n".join(lines), max_lines=limit)
    return out


def generate_claim_verdict_interface(params: dict, tab_label: Optional[str] = None) -> str:
    verdicts = _normalize_verdicts(params.get("verdicts"), _MAX_MAX_EVIDENCE, _DEFAULT_MAX_CHARS)
    last = params.get("last") if isinstance(params.get("last"), dict) else {}
    last_op = str(params.get("last_op") or "")
    last_error = params.get("last_error") or ""

    if verdicts or last or last_op:
        result: Optional[dict] = {"success": not last_error, "error": last_error}
    else:
        result = None

    def success_lines(res: dict):
        lines: list[str] = []
        if res.get("error"):
            lines.append(f"  Error: {res['error']}")
        if last:
            lines.append(
                f"  Verdict: {last.get('name', '')}  {last.get('verdict', '')}  "
                f"confidence={last.get('confidence', 0.0):.2f}"
            )
            if last.get("rationale"):
                for rline in _cap(last["rationale"], _RATIONALE_CHARS).splitlines()[:_VERDICT_LINES]:
                    lines.append(f"    {rline}" if rline else "")
            for cite in last.get("citations", [])[:5]:
                lines.append(
                    f"    [{cite.get('stance', '?')}] {cite.get('source', '-')} "
                    f"c{cite.get('confidence', 0.0):.2f}"
                )
        lines.append(f"  Verdicts: {len(verdicts)}")
        for v in list(verdicts.values())[:_VERDICT_LINES]:
            lines.append(f"    - {v['name']}: {v['claim']}")
        return lines

    rendered = build_interface(
        _APP_ID,
        tab_label,
        [f"  Verdicts: {len(verdicts)}  Last: {last.get('name', '-') or '-'}"],
        result,
        success_lines,
        'Not executed yet. Run execute with {"op": "set", "name": "x", "claim": "...", "evidence": [...]}.',
    )
    return _cap_lines(rendered.splitlines())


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


class ClaimVerdictHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_claim_verdict_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        config = _app_config_from(params, self)
        key = _verdict_key(agent_id)
        state = _VERDICTS.get(key, {})
        result = execute_claim_verdict(params, config=config, state=state)

        new_state = result.pop("_state", {"verdicts": {}, "last": {}})
        _VERDICTS[key] = new_state

        last = new_state.get("last") or {}
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "verdicts": new_state.get("verdicts", {}),
                    "last": last,
                    "last_op": result.get("op", ""),
                    "last_error": result.get("error", ""),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"claim_verdict: {result.get('op', 'evaluate')}"
        )
