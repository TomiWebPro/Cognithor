"""Deterministic offline cross-source claim clustering held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. A capped
registry of source-tagged claims is registered with op=add and clustered with
op=cluster; the last result (registry + clusters + hand-offs) is echoed to this
app's own tab via _update_tabs under the same _tab_label so it survives the
per-turn context rebuild (the grounding_check/source_diversity tab-authoritative
pattern — issue #115; the module-local _STATE map is a fallback only). No
filesystem, network or shell I/O, no code execution and no writes to any other
tab. Stdlib json/re only; no new shared helper.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "claim_cluster"
_OPS = {"add", "cluster", "list", "get", "clear"}
_STANCES = {"supports", "contradicts", "neutral"}

_DEFAULT_THRESHOLD = 0.55
_DEFAULT_MIN_SOURCES = 2
_DEFAULT_MAX_CLAIMS = 80
_DEFAULT_MAX_CLUSTERS = 25
_DEFAULT_MAX_MEMBERS = 8
_DEFAULT_MAX_CHARS = 240

_HARD_MAX_CLAIMS = 200
_HARD_MAX_CLUSTERS = 60
_HARD_MAX_MEMBERS = 20
_HARD_MAX_CHARS = 1000
_INPUT_CLAIM_CAP = 400          # hard cap on JSON list length before slicing
_ID_CAP = 120
_TEXT_CAP = 2000
_SOURCE_CAP = 120

_STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "of", "in", "on", "to", "for", "is", "are",
    "was", "were", "be", "been", "by", "with", "at", "as", "it", "its", "that",
    "this", "from", "than", "then", "has", "have", "had", "did", "does", "do",
    "not", "no", "but", "if", "so", "into", "about", "over", "under", "after",
    "before", "between", "up", "down", "out", "off", "again", "more", "most",
    "can", "could", "would", "should", "will", "shall", "may", "might", "must",
    "percent", "pct",
})
# Canonicalise number words so "12%" and "twelve percent" share a token.
_NUMBER_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13",
    "fourteen": "14", "fifteen": "15", "sixteen": "16", "seventeen": "17",
    "eighteen": "18", "nineteen": "19", "twenty": "20", "thirty": "30",
    "forty": "40", "fifty": "50", "hundred": "100", "thousand": "1000",
}
_TOKEN_RE = re.compile(r"[a-z0-9]+")

_CLUSTER_LINES = 12             # cluster rows shown in the interface
_MEMBER_LINES = 4               # member ids shown per cluster row
_INTERFACE_LINES = 50

# Confidence assigned to verdict hand-off evidence by cluster verdict.
_CONFIDENCE = {"corroborated": 0.8, "contested": 0.6, "single": 0.5}

# Fallback only; tab state (claims_state param) is authoritative.
_STATE: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _cap_ex(value, max_chars: int):
    """Return (capped single-line text, was_truncated)."""
    if value is None:
        return "", False
    text = " ".join(str(value).split())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, tr


def _cap(value, max_chars: int) -> str:
    return _cap_ex(value, max_chars)[0]


def _parse_threshold(value) -> Optional[float]:
    """Return a threshold in [0, 1], or None on bad/out-of-range input."""
    if value in (None, ""):
        return _DEFAULT_THRESHOLD
    try:
        t = float(value)
    except (TypeError, ValueError):
        return None
    if t != t or t < 0.0 or t > 1.0:  # NaN guard + range
        return None
    return t


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "claims": [], "claim_count": 0,
        "clusters": [], "cluster_count": 0,
        "corroborated_count": 0, "contested_count": 0, "single_source_count": 0,
        "verdict_params": [], "draft_hint": "", "truncated": False,
    }


def _positive_rows(state: dict) -> list[dict]:
    rows = state.get("claims") if isinstance(state.get("claims"), list) else []
    return [dict(c) for c in rows if isinstance(c, dict)]


def _normalize_claims(raw, max_claims: int):
    """Return (claims, error, truncated) from a JSON list of claim objects."""
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return None, "claims_json must be a valid JSON array of claim objects", False
    if not isinstance(data, list):
        return None, "claims_json must be a JSON array of claim objects", False
    if len(data) > _INPUT_CLAIM_CAP:
        return None, f"claims_json has {len(data)} claims (max {_INPUT_CLAIM_CAP})", False

    claims = []
    seen = set()
    truncated = len(data) > max_claims
    char_tr = False
    for row in data[:max_claims]:
        if not isinstance(row, dict):
            return None, "each claim must be an object", False
        cid, c1 = _cap_ex(row.get("id"), _ID_CAP)
        text, c2 = _cap_ex(row.get("text"), _TEXT_CAP)
        source, c3 = _cap_ex(row.get("source"), _SOURCE_CAP)
        char_tr = char_tr or c1 or c2 or c3
        if not cid or not text or not source:
            return None, "each claim needs non-empty id, text and source", False
        stance = str(row.get("stance") or "supports").strip().lower()
        if stance not in _STANCES:
            return None, f"invalid stance {stance!r} (want supports|contradicts|neutral)", False
        if cid in seen:
            truncated = True
            continue
        seen.add(cid)
        claims.append({"id": cid, "text": text, "source": source, "stance": stance})
    if not claims:
        return None, "claims_json must contain at least one valid claim", False
    return claims, "", bool(truncated or char_tr)


def _tokens(text: str) -> frozenset:
    tokens = []
    for raw in _TOKEN_RE.findall(str(text).lower()):
        t = _NUMBER_WORDS.get(raw, raw)
        if len(t) > 1 and t not in _STOPWORDS:
            tokens.append(t)
    return frozenset(tokens)


def _similarity(a: frozenset, b: frozenset) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    union = len(a | b)
    return round(len(a & b) / union, 4) if union else 0.0


def _cluster_claims(claims: list[dict], threshold: float, min_sources: int,
                    max_clusters: int, max_members: int, max_chars: int):
    """Return (rows, verdict_params, draft_hint, truncated)."""
    ordered = sorted(claims, key=lambda c: c["id"])
    raw_clusters = []
    for claim in ordered:
        toks = _tokens(claim["text"])
        placed = False
        for cl in raw_clusters:
            sim = _similarity(cl["tokens"], toks)
            if sim >= threshold:
                cl["members"].append({"claim": claim, "sim": sim})
                placed = True
                break
        if not placed:
            raw_clusters.append({"tokens": toks, "members": [{"claim": claim, "sim": 1.0}]})

    rows = []
    evidence_by_id = {}
    truncated = False
    for idx, cl in enumerate(raw_clusters):
        members = cl["members"]
        rep_claim = min((m["claim"] for m in members), key=lambda c: c["id"])
        member_ids = [m["claim"]["id"] for m in members]
        sources = sorted({m["claim"]["source"] for m in members})
        stances = sorted({m["claim"]["stance"] for m in members})
        conflict = "supports" in stances and "contradicts" in stances
        source_count = len(sources)
        verdict = (
            "contested" if conflict
            else ("corroborated" if source_count >= min_sources else "single")
        )
        score = round(sum(m["sim"] for m in members) / len(members), 4)
        cid = f"k{idx + 1}"
        if len(member_ids) > max_members or len(sources) > max_members:
            truncated = True
        rep, rep_tr = _cap_ex(rep_claim["text"], max_chars)
        truncated = truncated or rep_tr
        rows.append({
            "id": cid,
            "representative": rep,
            "member_ids": member_ids[:max_members],
            "sources": sources[:max_members],
            "source_count": source_count,
            "stances": stances,
            "verdict": verdict,
            "conflict": conflict,
            "score": score,
        })
        conf = _CONFIDENCE[verdict]
        evidence = []
        for m in members[:max_members]:
            evidence.append({
                "text": _cap(m["claim"]["text"], max_chars),
                "source": _cap(m["claim"]["source"], _SOURCE_CAP),
                "stance": m["claim"]["stance"],
                "confidence": conf,
            })
        evidence_by_id[cid] = evidence

    rows.sort(key=lambda r: (-r["source_count"], -r["score"], r["id"]))
    if len(rows) > max_clusters:
        rows = rows[:max_clusters]
        truncated = True

    verdict_params = []
    for r in rows:
        verdict_params.append({
            "op": "set",
            "name": r["id"],
            "claim": r["representative"],
            "evidence": evidence_by_id.get(r["id"], []),
            "then_evaluate": True,
        })

    draft_hint = ""
    for r in rows:
        if r["verdict"] == "corroborated":
            draft_hint = json.dumps({
                "op": "add_claim",
                "claim": r["representative"],
                "source_ids": ",".join(r["sources"]),
            }, ensure_ascii=False)
            break

    return rows, verdict_params, draft_hint, bool(truncated)


def _counts(rows: list[dict]):
    return (
        sum(1 for r in rows if r["verdict"] == "corroborated"),
        sum(1 for r in rows if r["conflict"]),
        sum(1 for r in rows if r["source_count"] == 1),
    )


def _result_base(op: str, claim_count: int, rows: list[dict], verdict_params: list,
                 draft_hint: str, claims: list[dict], truncated: bool, summary: str):
    corroborated, contested, single = _counts(rows)
    return {
        "success": True, "op": op,
        "claim_count": claim_count, "cluster_count": len(rows),
        "clusters": rows,
        "corroborated_count": corroborated,
        "contested_count": contested,
        "single_source_count": single,
        "verdict_params": verdict_params,
        "draft_hint": draft_hint,
        "truncated": bool(truncated),
        "past_action_summary": summary,
        "_state": {
            "has_executed": True, "last_op": op, "last_error": "",
            "claims": claims, "claim_count": claim_count,
            "clusters": rows, "cluster_count": len(rows),
            "corroborated_count": corroborated,
            "contested_count": contested,
            "single_source_count": single,
            "verdict_params": verdict_params,
            "draft_hint": draft_hint,
            "truncated": bool(truncated),
        },
    }


def execute_claim_cluster(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}

    threshold = _parse_threshold(
        params.get("threshold", config.get("threshold", _DEFAULT_THRESHOLD))
    )
    min_sources = _clamp_int(
        params.get("min_sources", config.get("min_sources", _DEFAULT_MIN_SOURCES)),
        _DEFAULT_MIN_SOURCES, 1, 10,
    )
    max_claims = _clamp_int(
        params.get("max_claims", config.get("max_claims", _DEFAULT_MAX_CLAIMS)),
        _DEFAULT_MAX_CLAIMS, 1, _HARD_MAX_CLAIMS,
    )
    max_clusters = _clamp_int(
        params.get("max_clusters", config.get("max_clusters", _DEFAULT_MAX_CLUSTERS)),
        _DEFAULT_MAX_CLUSTERS, 1, _HARD_MAX_CLUSTERS,
    )
    max_members = _clamp_int(
        params.get("max_members", config.get("max_members", _DEFAULT_MAX_MEMBERS)),
        _DEFAULT_MAX_MEMBERS, 1, _HARD_MAX_MEMBERS,
    )
    max_chars = _clamp_int(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )

    op = str(params.get("op") or "cluster").strip().lower()
    error = ""
    if op not in _OPS:
        error = f"Unknown op: {op}"
    if not error and threshold is None:
        error = "threshold must be a number between 0 and 1"

    if not error and op == "clear":
        empty = _empty_state()
        result = _result_base("clear", 0, [], [], "", [], False, "claim_cluster: cleared")
        result["_state"] = empty
        return result

    if not error and op == "list":
        claims = _positive_rows(state)
        rows = [{"id": c.get("id", ""), "source": c.get("source", ""),
                 "stance": c.get("stance", "supports")} for c in claims[:max_claims]]
        result = {
            "success": True, "op": "list", "claim_count": len(rows),
            "claims": rows, "truncated": len(claims) > max_claims,
            "past_action_summary": f"claim_cluster: listed {len(rows)} claims",
        }
        next_state = dict(state)
        next_state["has_executed"] = True
        next_state["last_op"] = "list"
        next_state["last_error"] = ""
        result["_state"] = next_state
        return result

    if not error and op == "get":
        cid = str(params.get("id") or "").strip()
        clusters = state.get("clusters") if isinstance(state.get("clusters"), list) else []
        found = next((c for c in clusters if isinstance(c, dict) and c.get("id") == cid), None)
        if found is None:
            error = f"unknown cluster: {cid}"
        else:
            result = {
                "success": True, "op": "get", "cluster": found,
                "claim_count": len(_positive_rows(state)),
                "cluster_count": 1,
                "past_action_summary": f"claim_cluster: get {cid}",
            }
            next_state = dict(state)
            next_state["has_executed"] = True
            next_state["last_op"] = "get"
            next_state["last_error"] = ""
            result["_state"] = next_state
            return result

    inline = False
    truncated = False
    claims = _positive_rows(state)
    raw = params.get("claims_json")
    if not error and op == "add":
        if raw in (None, ""):
            error = "claims_json is required for op=add"
        else:
            parsed, perr, ptr = _normalize_claims(raw, max_claims)
            if perr:
                error = perr
            else:
                truncated = truncated or ptr
                by_id = {c.get("id", ""): c for c in claims}
                for c in parsed:
                    by_id[c["id"]] = c
                claims = sorted(by_id.values(), key=lambda c: c.get("id", ""))
                if len(claims) > max_claims:
                    claims = claims[:max_claims]
                    truncated = True
    elif not error and op == "cluster":
        if raw not in (None, ""):
            parsed, perr, ptr = _normalize_claims(raw, max_claims)
            if perr:
                error = perr
            else:
                claims = parsed
                truncated = truncated or ptr
                inline = True
        elif not claims:
            error = "no claims registered (use op=add or pass claims_json)"

    if not error and op == "add":
        result = _result_base(
            "add", len(claims), [], [], "", claims, truncated,
            f"claim_cluster: claims={len(claims)} added",
        )
        result["_inline"] = False
        return result

    if not error and op == "cluster":
        rows, verdict_params, draft_hint, cl_tr = _cluster_claims(
            claims, threshold, min_sources, max_clusters, max_members, max_chars,
        )
        truncated = truncated or cl_tr
        summary = (
            f"claim_cluster: claims={len(claims)} clusters={len(rows)} "
            f"contested={sum(1 for r in rows if r['conflict'])}"
        )
        result = _result_base(
            "cluster", len(claims), rows, verdict_params, draft_hint,
            [] if inline else claims, truncated, summary,
        )
        result["_inline"] = inline
        return result

    failed_state = _empty_state()
    failed_state.update({
        "has_executed": True, "last_op": op, "last_error": error,
        "claims": claims, "claim_count": len(claims), "truncated": bool(truncated),
    })
    return {
        "success": False, "op": op, "claim_count": len(claims),
        "cluster_count": 0, "clusters": [], "corroborated_count": 0,
        "contested_count": 0, "single_source_count": 0,
        "verdict_params": [], "draft_hint": "", "truncated": bool(truncated),
        "error": error,
        "past_action_summary": f"claim_cluster failed: {error}",
        "_state": failed_state,
    }


def _render_clusters(state: dict) -> list[str]:
    lines = []
    clusters = state.get("clusters") if isinstance(state.get("clusters"), list) else []
    for c in clusters[:_CLUSTER_LINES]:
        if not isinstance(c, dict):
            continue
        members = c.get("member_ids") if isinstance(c.get("member_ids"), list) else []
        lines.append(
            f"  {c.get('id', '?')} [{c.get('verdict', '?')}] src={c.get('source_count', 0)} "
            f"score={c.get('score', 0)} rep={_cap(c.get('representative', ''), 80)}"
        )
        lines.append(
            "    members: " + ", ".join(str(m) for m in members[:_MEMBER_LINES])
            + (" ..." if len(members) > _MEMBER_LINES else "")
        )
    return lines


def generate_claim_cluster_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = params.get("claims_state") if isinstance(params.get("claims_state"), dict) else {}
    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    verdict_params = state.get("verdict_params") if isinstance(state.get("verdict_params"), list) else []

    result = None
    if has_executed:
        result = {
            "success": not last_error, "error": last_error,
            "claim_count": state.get("claim_count", 0),
            "cluster_count": state.get("cluster_count", 0),
            "corroborated_count": state.get("corroborated_count", 0),
            "contested_count": state.get("contested_count", 0),
            "single_source_count": state.get("single_source_count", 0),
            "clusters": state.get("clusters", []),
            "verdict_params": verdict_params,
            "draft_hint": state.get("draft_hint", ""),
        }

    request_lines = [
        f"  Claims: {state.get('claim_count', 0)}  Clusters: {state.get('cluster_count', 0)}  "
        f"Corroborated: {state.get('corroborated_count', 0)}  "
        f"Contested: {state.get('contested_count', 0)}  "
        f"Single: {state.get('single_source_count', 0)}",
    ]
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(res: dict):
        lines = []
        if res.get("clusters"):
            lines.extend(_render_clusters(res))
        else:
            lines.append("  No clusters yet. Run op=cluster after adding claims.")
        if res.get("verdict_params"):
            lines.append("  Next: " + _cap(
                json.dumps(res["verdict_params"][0], ensure_ascii=False), 400,
            ))
        if res.get("draft_hint"):
            lines.append("  Draft: " + _cap(res["draft_hint"], 400))
        return lines

    rendered = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"op":"add","claims_json":'
        '"[{\\"id\\":\\"c1\\",\\"text\\":\\"Revenue rose 12%\\",\\"source\\":\\"S1\\"}]"}.',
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
            app_id = str(row.get("app_id") or "")
            label = str(row.get("tab_label") or "")
            raw = row.get("params")
            params = json.loads(raw) if raw else {}
        except Exception:
            continue
        if app_id != _APP_ID:
            continue
        if tab_label and label and label != tab_label:
            continue
        if isinstance(params, dict) and isinstance(params.get("claims_state"), dict):
            return params["claims_state"]
    return {}


class ClaimClusterHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_claim_cluster_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("claims_state")
        if not isinstance(state, dict) or not state:
            state = _tab_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
        if not state:
            state = _STATE.get(key, {})

        result = execute_claim_cluster(params, config=config, state=state)
        new_state = result.pop("_state", {})
        inline = bool(result.pop("_inline", False))

        if result.get("success") and not inline:
            _STATE[key] = dict(new_state)
        elif not result.get("success"):
            new_state = dict(state)
            new_state["has_executed"] = True
            new_state["last_error"] = result.get("error", "")
        # Inline one-shot cluster: leave both tab state and _STATE untouched.

        if tab_label and not inline:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "claims_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"claim_cluster: {result.get('op', 'cluster')}"
        )
