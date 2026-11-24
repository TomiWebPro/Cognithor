"""Read-only deterministic claim-scope integrity gate held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. A bounded set
of evidence rows {id, text, population?} and claim rows {id?, text, evidence:[ids]}
is kept per agent; op=audit matches a fixed table of quantifier cues in each
claim against a fixed table of population/scope cues in its cited evidence and
classifies scoped|overgeneralized|unknown, emitting capped rows with rewrite
hints, counts, a dirty flag and a ready-to-paste answer_draft fix sketch. The
state and last audit are echoed to this app's own tab via _update_tabs under
the same _tab_label so they survive the per-turn context rebuild (the
temporal_audit / claim_cluster tab-authoritative pattern — issue #115; no
module-global ledger). No filesystem, network or shell I/O, no code execution,
no source rewrites. Stdlib json/re only; no new shared helper (reuses
apps/_lib/interface and apps/_lib/output).
"""
from __future__ import annotations

import json
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "generality_audit"
_OPS = {"audit", "set_evidence", "set_claims", "clear"}
_SCOPE_MODES = {"strict", "balanced", "loose"}

_DEFAULT_MAX_CLAIMS = 20
_DEFAULT_MAX_EVIDENCE = 40
_DEFAULT_MAX_ROWS = 20
_DEFAULT_MAX_CHARS = 240
_HARD_MAX_CLAIMS = 40
_HARD_MAX_EVIDENCE = 80
_HARD_MAX_ROWS = 40
_HARD_MAX_CHARS = 500

_INPUT_LIST_CAP = 200        # hard cap on JSON list length before slicing
_EVIDENCE_REF_CAP = 20       # cap on evidence ids cited by a single claim
_QUANT_CAP = 3               # max quantifier cues retained per claim
_SCOPE_CUE_CAP = 4           # max scope cues retained per evidence/row
_ID_CAP = 80
_POPULATION_CAP = 80
_ROW_LINES = 12              # audit rows shown in the interface
_INTERFACE_LINES = 50

_EMPTY_HINT = (
    'Not executed yet. Run execute with {"claims":[{"id":"c1",'
    '"text":"All users prefer X","evidence":["e1"]}],'
    '"evidence":[{"id":"e1","text":"42 of 50 surveyed users preferred X"}]}.'
)


def _q(name, pattern):
    return (name, re.compile(pattern, re.I))


# Fixed, deterministic quantifier tables. Category order is priority:
# universal (0) > near-universal (1) > hedged (2); ties break by text position.
_QUANT_TABLE = [
    (0, [
        _q("without exception", r"without\s+(?:any\s+)?exception"),
        _q("100%", r"100\s*%"),
        _q("always", r"\balways\b"),
        _q("never", r"\bnever\b"),
        _q("every", r"\bevery\b"),
        _q("each", r"\beach\b"),
        _q("none", r"\bnone\b"),
        _q("all", r"\ball\b"),
        _q("no", r"\bno\b"),
        _q("any", r"\bany\b"),
    ]),
    (1, [
        _q("nearly all", r"nearly\s+all"),
        _q("in general", r"in\s+general"),
        _q("majority", r"\bmajorit(?:y|ies)\b"),
        _q("typically", r"\btypically\b"),
        _q("generally", r"\bgenerally\b"),
        _q("usually", r"\busually\b"),
        _q("often", r"\boften\b"),
        _q("most", r"\bmost\b"),
    ]),
    (2, [
        _q("in some cases", r"in\s+some\s+cases"),
        _q("a number of", r"a\s+number\s+of"),
        _q("several", r"\bseveral\b"),
        _q("many", r"\bmany\b"),
        _q("some", r"\bsome\b"),
        _q("might", r"\bmight\b"),
        _q("may", r"\bmay\b"),
        _q("can", r"\bcan\b"),
    ]),
]

# Fixed evidence-scope tables. Signal names drive the scope_mode rules; labels
# are human-readable qualifiers used by the concrete rewrite.
_SCOPE_TABLE = [
    _q("sample_explicit", r"(?:n\s*=\s*\d+|sample\s+of\s+\d+|sample\s+size\s+of\s+\d+)"),
    _q("sample_word", r"\b(?:participants|subjects|respondents|surveyed|cohort)\b"),
    _q("locality", r"(?:in\s+this\s+study|in\s+our\s+(?:study|experiment)|among|"
                   r"limited\s+to|in\s+a\s+single|one\s+case|observational|"
                   r"retrospective|in\s+(?:19|20)\d{2})"),
    _q("universal", r"(?:across\s+all|all\s+(?:tested|sites|regions|cases)|"
                    r"every\s+(?:site|region|case|subject)|globally|worldwide|"
                    r"in\s+all)"),
]
_SCOPE_LABEL = {
    "sample_explicit": "this sample",
    "sample_word": "this survey",
    "locality": "this study",
    "universal": "all tested cases",
}

# Universal cue -> hedged replacement used by the concrete rewrite.
_HEDGE = {
    "without exception": "usually",
    "100%": "most",
    "always": "often",
    "never": "rarely",
    "every": "many",
    "each": "many",
    "none": "few",
    "all": "many",
    "no": "few",
    "any": "some",
}


def _cap_ex(value, max_chars: int):
    """Return (capped single-line text, was_truncated)."""
    if value is None:
        return "", False
    text = " ".join(str(value).split())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, bool(tr)


def _cap(value, max_chars: int) -> str:
    return _cap_ex(value, max_chars)[0]


# #159 stand-in: gate lands apps/_lib/state.py::parse_cap; drop local copy.
def _parse_cap(value, default: int, lo: int, hi: int):
    """Return (value, ok). None/'' = default; bad/out-of-range = (default, False)."""
    if value is None or value == "":
        return default, True
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default, False
    if n < lo or n > hi:
        return default, False
    return n, True


def _as_list(raw):
    """Return (list|None, error). Accept a list or a JSON string of a list."""
    if raw in (None, ""):
        return None, ""
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return None, "must be a valid JSON array"
    else:
        data = raw
    if not isinstance(data, list):
        return None, "must be a JSON array of objects"
    return data, ""


def _detect_quantifiers(text: str):
    """Return (primary_name, primary_category, names, detected_list)."""
    hits = []
    for category, rules in _QUANT_TABLE:
        for name, rx in rules:
            match = rx.search(text)
            if match:
                hits.append((category, match.start(), name))
    if not hits:
        return "", -1, [], []
    hits.sort(key=lambda h: (h[0], h[1]))
    primary_category, _pos, primary_name = hits[0]
    names: list[str] = []
    for _cat, _pos, name in hits:
        if name not in names:
            names.append(name)
        if len(names) >= _QUANT_CAP:
            break
    return primary_name, primary_category, names, hits


def _detect_scope(text: str, population: str):
    """Return (signals:set[str], cues:list[str], label:str).

    cues are the actual matched phrases (human-observable); label is a readable
    population qualifier used by the rewrite.
    """
    signals: set[str] = set()
    cues: list[str] = []
    labels: list[str] = []
    for name, rx in _SCOPE_TABLE:
        match = rx.search(text)
        if match:
            signals.add(name)
            phrase = " ".join(match.group(0).split())
            if phrase and phrase not in cues:
                cues.append(phrase)
            label = _SCOPE_LABEL.get(name, name)
            if label not in labels:
                labels.append(label)
            if len(cues) >= _SCOPE_CUE_CAP:
                break
    label = ""
    if population:
        signals.add("population")
        cues.insert(0, population)
        label = population
    elif labels:
        # Prefer the first restricting cue label (sample/survey before locality).
        label = labels[0]
    return signals, cues[:_SCOPE_CUE_CAP], label


def _normalize_evidence(raw, max_evidence: int, max_chars: int):
    """Return (rows|None, error, char_truncated)."""
    data, err = _as_list(raw)
    if err:
        return None, f"evidence {err}", False
    if not data:
        return None, "evidence must be a non-empty JSON array", False
    if len(data) > _INPUT_LIST_CAP:
        return None, f"evidence has {len(data)} rows (max {_INPUT_LIST_CAP})", False
    out: list[dict] = []
    by_id: dict[str, int] = {}
    char_tr = False
    for idx, item in enumerate(data[:max_evidence], 1):
        if not isinstance(item, dict):
            return None, f"evidence #{idx} must be an object", False
        eid, t1 = _cap_ex(item.get("id"), _ID_CAP)
        if not eid:
            return None, f"evidence #{idx} needs a non-empty id", False
        text, t2 = _cap_ex(item.get("text"), max_chars)
        if not text:
            return None, f"evidence #{idx} needs a non-empty text", False
        population, t3 = _cap_ex(item.get("population"), _POPULATION_CAP)
        char_tr = char_tr or t1 or t2 or t3
        signals, cues, scope_label = _detect_scope(text, population)
        row = {
            "id": eid,
            "text": text,
            "population": population,
            "scope_signals": sorted(signals),
            "scope_cues": cues,
            "scope_label": scope_label,
        }
        if eid in by_id:
            out[by_id[eid]] = row
        else:
            by_id[eid] = len(out)
            out.append(row)
    return out, "", bool(char_tr or len(data) > max_evidence)


def _normalize_claims(raw, max_claims: int, max_chars: int):
    """Return (rows|None, error, char_truncated)."""
    data, err = _as_list(raw)
    if err:
        return None, f"claims {err}", False
    if not data:
        return None, "claims must be a non-empty JSON array", False
    if len(data) > _INPUT_LIST_CAP:
        return None, f"claims has {len(data)} rows (max {_INPUT_LIST_CAP})", False
    out: list[dict] = []
    seen: set[str] = set()
    char_tr = False
    for idx, item in enumerate(data[:max_claims], 1):
        if not isinstance(item, dict):
            return None, f"claim #{idx} must be an object", False
        text, t1 = _cap_ex(item.get("text"), max_chars)
        if not text:
            return None, f"claim #{idx} needs a non-empty text", False
        cid, t2 = _cap_ex(item.get("id"), _ID_CAP)
        if not cid:
            cid = f"c{idx}"
        if cid in seen:
            return None, f"claim #{idx} duplicate id {cid!r}", False
        seen.add(cid)
        refs = item.get("evidence")
        if refs in (None, ""):
            refs = []
        if not isinstance(refs, list):
            return None, f"claim #{idx} evidence must be a list of ids", False
        eids: list[str] = []
        for ref in refs[:_EVIDENCE_REF_CAP]:
            rid, t3 = _cap_ex(ref, _ID_CAP)
            char_tr = char_tr or t3
            if rid and rid not in eids:
                eids.append(rid)
        char_tr = char_tr or t1 or t2
        out.append({"id": cid, "text": text, "evidence": eids})
    return out, "", bool(char_tr or len(data) > max_claims)


def _overgeneralizes(signals: set[str], mode: str) -> bool:
    scoped = {"sample_explicit", "sample_word", "locality", "population"}
    if mode == "strict":
        return bool(signals & scoped)
    if mode == "balanced":
        return bool(signals & {"sample_explicit", "sample_word", "locality"})
    # loose: explicit sample size only
    return "sample_explicit" in signals


def _rewrite(text: str, quant_names: list[str], cited: list[dict], max_chars: int):
    """Return (capped rewrite, was_truncated)."""
    out = text
    for name in sorted(set(quant_names), key=len, reverse=True):
        repl = _HEDGE.get(name)
        if not repl:
            continue
        if name == "100%":
            out = re.sub(r"100\s*%", repl, out, flags=re.I)
        else:
            out = re.sub(r"\b" + re.escape(name) + r"\b", repl, out, flags=re.I)
    population = ""
    for ev in cited:
        if ev.get("population"):
            population = ev["population"]
            break
    if not population:
        for ev in cited:
            if ev.get("scope_label"):
                population = ev["scope_label"]
                break
    if population:
        out = out.rstrip(" .") + " (in " + population + ")"
    capped, tr = _cap_ex(out, max_chars)
    return capped, tr


def _audit(evidence: list[dict], claims: list[dict], scope_mode: str,
           max_rows: int, max_chars: int):
    """Return (rows, counts, rewrite_params, truncated)."""
    by_id = {e["id"]: e for e in evidence}
    rows: list[dict] = []
    counts = {"cued": 0, "scoped": 0, "overgeneralized": 0, "unknown": 0}
    truncated = False
    rewrites: list[str] = []

    for claim in claims:
        primary, category, qnames, _hits = _detect_quantifiers(claim["text"])
        if qnames:
            counts["cued"] += 1

        cited = [by_id[eid] for eid in claim["evidence"] if eid in by_id]
        signals: set[str] = set()
        scope_cues: list[str] = []
        for ev in cited:
            signals.update(ev.get("scope_signals", []))
            for cue in ev.get("scope_cues", []):
                if cue not in scope_cues:
                    scope_cues.append(cue)
        cue_display = "/".join(scope_cues[:_SCOPE_CUE_CAP])

        verdict = "unknown"
        reason = "unknown"
        rewrite = ""
        if not qnames:
            reason = "no quantifier to check"
        elif not cited:
            reason = "no resolvable cited evidence"
        elif category != 0:
            verdict = "scoped"
            reason = f'non-universal quantifier "{primary}" needs no scope fix'
        elif _overgeneralizes(signals, scope_mode):
            verdict = "overgeneralized"
            cue = cue_display or "/".join(sorted(signals))
            reason = (f'universal "{primary}" rests on scoped evidence '
                      f'{",".join(e["id"] for e in cited)} ({cue})')
            rewrite, tr = _rewrite(claim["text"], qnames, cited, max_chars)
            truncated = truncated or tr
            if rewrite:
                rewrites.append(rewrite)
        elif "universal" in signals:
            verdict = "scoped"
            reason = f'universal "{primary}" backed by explicitly universal evidence'
        else:
            reason = f'universal "{primary}" has no scope signal in cited evidence'

        counts[verdict] += 1
        rows.append({
            "id": claim["id"],
            "claim": _cap(claim["text"], max_chars),
            "quantifier": "/".join(qnames),
            "scope_cues": _cap(cue_display, max_chars),
            "verdict": verdict,
            "reason": _cap(reason, max_chars),
            "rewrite": rewrite,
        })

    if len(rows) > max_rows:
        rows = rows[:max_rows]
        truncated = True

    rewrite_params = ""
    if rewrites:
        sketch = {
            "app_id": "answer_draft",
            "action": {
                "op": "init",
                "title": "Scope-corrected claims",
                "claims": [{"text": r} for r in rewrites[:max_rows]],
            },
        }
        rewrite_params, tr = _cap_ex(
            json.dumps(sketch, ensure_ascii=False), max_chars,
        )
        truncated = truncated or tr
    return rows, counts, rewrite_params, truncated


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "evidence": [], "claims": [],
        "evidence_count": 0, "claim_count": 0, "cued_count": 0,
        "scoped_count": 0, "overgeneralized_count": 0, "unknown_count": 0,
        "dirty": False, "scope_mode": "balanced", "rows": [],
        "rewrite_params": "", "truncated": False,
    }


def _state_rows(state: dict, key: str) -> list[dict]:
    rows = state.get(key) if isinstance(state.get(key), list) else []
    return [dict(r) for r in rows if isinstance(r, dict)]


def _result_base(op: str, state: dict, summary: str) -> dict:
    return {
        "success": True, "op": op,
        "dirty": bool(state.get("dirty")),
        "claim_count": state.get("claim_count", 0),
        "evidence_count": state.get("evidence_count", 0),
        "cued_count": state.get("cued_count", 0),
        "scoped_count": state.get("scoped_count", 0),
        "overgeneralized_count": state.get("overgeneralized_count", 0),
        "unknown_count": state.get("unknown_count", 0),
        "rows": state.get("rows", []),
        "rewrite_params": state.get("rewrite_params", ""),
        "truncated": bool(state.get("truncated")),
        "past_action_summary": summary,
    }


def execute_generality_audit(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}

    op = str(params.get("op") or "audit").strip().lower()
    max_claims, ok1 = _parse_cap(
        params.get("max_claims", _DEFAULT_MAX_CLAIMS),
        _DEFAULT_MAX_CLAIMS, 1, _HARD_MAX_CLAIMS,
    )
    max_evidence, ok2 = _parse_cap(
        params.get("max_evidence", _DEFAULT_MAX_EVIDENCE),
        _DEFAULT_MAX_EVIDENCE, 1, _HARD_MAX_EVIDENCE,
    )
    max_rows, ok3 = _parse_cap(
        params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
        _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS,
    )
    max_chars, ok4 = _parse_cap(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    scope_mode = str(
        params.get("scope_mode", config.get("scope_mode", "balanced")) or "balanced"
    ).strip().lower()

    error = ""
    if op not in _OPS:
        error = f"Unknown op: {op!r} (want audit|set_evidence|set_claims|clear)"
    elif not (ok1 and ok2 and ok3 and ok4):
        error = "max_claims/max_evidence/max_rows/max_chars must be integers in range"
    elif scope_mode not in _SCOPE_MODES:
        error = f"Invalid scope_mode {scope_mode!r} (want strict|balanced|loose)"

    if not error and op == "clear":
        empty = _empty_state()
        result = _result_base("clear", empty, "generality_audit: cleared")
        result["_state"] = empty
        return result

    evidence = _state_rows(state, "evidence")
    claims = _state_rows(state, "claims")
    char_tr = False
    if not error and "evidence" in params and params.get("evidence") not in (None, ""):
        evidence, serr, tr1 = _normalize_evidence(params["evidence"], max_evidence, max_chars)
        char_tr = char_tr or tr1
        if serr:
            error = serr
    if not error and "claims" in params and params.get("claims") not in (None, ""):
        claims, cerr, tr2 = _normalize_claims(params["claims"], max_claims, max_chars)
        char_tr = char_tr or tr2
        if cerr:
            error = cerr

    if not error and op == "set_evidence":
        if "evidence" not in params or params.get("evidence") in (None, ""):
            error = "evidence is required for op=set_evidence"
        else:
            nxt = dict(state)
            nxt.update({
                "has_executed": True, "last_op": "set_evidence", "last_error": "",
                "evidence": evidence, "claims": claims,
                "evidence_count": len(evidence), "claim_count": len(claims),
                "cued_count": 0, "scoped_count": 0, "overgeneralized_count": 0,
                "unknown_count": 0, "dirty": False, "scope_mode": scope_mode,
                "rows": [], "rewrite_params": "", "truncated": bool(char_tr),
            })
            result = _result_base("set_evidence", nxt, f"generality_audit: evidence={len(evidence)}")
            result["_state"] = nxt
            return result

    if not error and op == "set_claims":
        if "claims" not in params or params.get("claims") in (None, ""):
            error = "claims is required for op=set_claims"
        else:
            nxt = dict(state)
            nxt.update({
                "has_executed": True, "last_op": "set_claims", "last_error": "",
                "evidence": evidence, "claims": claims,
                "evidence_count": len(evidence), "claim_count": len(claims),
                "cued_count": 0, "scoped_count": 0, "overgeneralized_count": 0,
                "unknown_count": 0, "dirty": False, "scope_mode": scope_mode,
                "rows": [], "rewrite_params": "", "truncated": bool(char_tr),
            })
            result = _result_base("set_claims", nxt, f"generality_audit: claims={len(claims)}")
            result["_state"] = nxt
            return result

    if not error and op == "audit":
        if not evidence:
            error = "evidence is required for audit (use op=set_evidence or pass evidence)"
        elif not claims:
            error = "claims are required for audit (use op=set_claims or pass claims)"

    if not error:
        rows, counts, rewrite_params, tr = _audit(
            evidence, claims, scope_mode, max_rows, max_chars,
        )
        truncated = bool(char_tr or tr)
        dirty = counts["overgeneralized"] > 0
        nxt = dict(state)
        nxt.update({
            "has_executed": True, "last_op": "audit", "last_error": "",
            "evidence": evidence, "claims": claims,
            "evidence_count": len(evidence), "claim_count": len(claims),
            "cued_count": counts["cued"], "scoped_count": counts["scoped"],
            "overgeneralized_count": counts["overgeneralized"],
            "unknown_count": counts["unknown"], "dirty": dirty,
            "scope_mode": scope_mode, "rows": rows,
            "rewrite_params": rewrite_params, "truncated": truncated,
        })
        summary = (
            f"generality_audit: dirty={'yes' if dirty else 'no'} "
            f"overgeneralized={counts['overgeneralized']} claims={len(claims)}"
            + (" (truncated)" if truncated else "")
        )
        result = _result_base("audit", nxt, summary)
        result["_state"] = nxt
        return result

    failed = dict(state)
    failed.update({
        "has_executed": True, "last_op": op, "last_error": error,
        "truncated": bool(char_tr),
    })
    return {
        "success": False, "op": op, "dirty": False,
        "claim_count": 0, "evidence_count": 0, "cued_count": 0,
        "scoped_count": 0, "overgeneralized_count": 0, "unknown_count": 0,
        "rows": [], "rewrite_params": "", "truncated": bool(char_tr),
        "error": error, "past_action_summary": f"generality_audit failed: {error}",
        "_state": failed,
    }


def generate_generality_audit_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state_raw = params.get("generality_state")
    state: dict = {}
    if isinstance(state_raw, dict):
        state = state_raw
    elif isinstance(state_raw, str) and state_raw.strip():
        try:
            loaded = json.loads(state_raw)
            if isinstance(loaded, dict):
                state = loaded
        except (ValueError, TypeError):
            state = {}

    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    result = None
    if has_executed:
        result = {
            "success": not last_error, "error": last_error,
            "rows": state.get("rows", []),
            "rewrite_params": state.get("rewrite_params", ""),
        }

    request_lines = [
        f"  Claims: {state.get('claim_count', 0)}  "
        f"Evidence: {state.get('evidence_count', 0)}  "
        f"Overgeneralized: {state.get('overgeneralized_count', 0)}  "
        f"Dirty: {'yes' if state.get('dirty') else 'no'}",
    ]
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(res: dict):
        lines = []
        rows = res.get("rows") if isinstance(res.get("rows"), list) else []
        for i, row in enumerate(rows[:_ROW_LINES], 1):
            if not isinstance(row, dict):
                continue
            mark = {"scoped": "✓", "overgeneralized": "✗", "unknown": "?"}.get(
                row.get("verdict"), "?"
            )
            lines.append(
                f"  [{i}] {mark} {row.get('id', '')} {row.get('quantifier') or '-'} "
                f"— {row.get('reason', '')}"
            )
        if len(rows) > _ROW_LINES:
            lines.append(f"  ... ({len(rows) - _ROW_LINES} more rows)")
        if res.get("rewrite_params"):
            lines.append("  Next: " + _cap(res["rewrite_params"], 400))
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
            if isinstance(row, dict):
                data = row
            elif hasattr(row, "keys"):  # sqlite3.Row
                data = dict(row)
            else:  # dataclass-style record
                data = vars(row)
            app_id = str(data.get("app_id") or "")
            label = str(data.get("tab_label") or "")
            raw = data.get("params")
            params = json.loads(raw) if raw else {}
        except Exception:
            continue
        if app_id != _APP_ID:
            continue
        if tab_label and label and label != tab_label:
            continue
        if isinstance(params, dict) and isinstance(params.get("generality_state"), dict):
            return params["generality_state"]
    return {}


def _seed_from(params: dict, key: str, max_rows: int, max_chars: int):
    """Return (rows|None, error) from an explicit *_state seed param."""
    raw = params.get(key)
    if raw in (None, ""):
        return None, ""
    if key == "evidence_state":
        return _normalize_evidence(raw, max_rows, max_chars)[:2]
    return _normalize_claims(raw, max_rows, max_chars)[:2]


class GeneralityAuditHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_generality_audit_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        max_claims, _ = _parse_cap(params.get("max_claims"), _DEFAULT_MAX_CLAIMS, 1, _HARD_MAX_CLAIMS)
        max_evidence, _ = _parse_cap(params.get("max_evidence"), _DEFAULT_MAX_EVIDENCE, 1, _HARD_MAX_EVIDENCE)
        max_chars, _ = _parse_cap(
            params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
        )

        state = params.get("generality_state")
        if isinstance(state, str) and state.strip():
            try:
                loaded = json.loads(state)
                state = loaded if isinstance(loaded, dict) else None
            except (ValueError, TypeError):
                state = None
        if not isinstance(state, dict) or not state:
            state = _tab_state(
                getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""),
            )

        # Explicit claim_state/evidence_state seeds win over the stored tab state.
        ev_seed, ev_err = _seed_from(params, "evidence_state", max_evidence, max_chars)
        cl_seed, cl_err = _seed_from(params, "claim_state", max_claims, max_chars)
        if ev_err or cl_err:
            result = {
                "success": False, "op": str(params.get("op") or "audit"),
                "error": ev_err or cl_err, "past_action_summary": f"generality_audit failed: {ev_err or cl_err}",
            }
            return result
        if ev_seed is not None or cl_seed is not None:
            seed = dict(state)
            if ev_seed is not None:
                seed["evidence"] = ev_seed
            if cl_seed is not None:
                seed["claims"] = cl_seed
            state = seed

        result = execute_generality_audit(params, config=config, state=state)
        new_state = result.pop("_state", {})

        # Errors leave the authoritative tab state untouched (clean failure).
        if result.get("success"):
            stored = dict(new_state)
        else:
            stored = dict(state)
            stored["has_executed"] = True
            stored["last_error"] = result.get("error", "")

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "generality_state": stored,
                    "evidence_state": stored.get("evidence", []),
                    "claim_state": stored.get("claims", []),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"generality_audit: {result.get('op', 'audit')}"
        )
