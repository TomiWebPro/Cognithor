"""Read-only deterministic temporal-validity gate held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. A bounded
set of sources ({id, published?, retrieved?, url?}) and claims ({text,
sources:[id], as_of?}) is cached per agent; op=audit detects fixed temporal
cue phrases, compares each cited source date to an explicit question_as_of
(and max_age_days), classifies each cued claim fresh/stale/undated/conflicting,
and emits capped rows, counts, a dirty flag and a ready-to-paste
query_planner.add_query refresh sketch. The cache and last audit are echoed to
this app's own tab via _update_tabs under the same _tab_label so they survive
the per-turn context rebuild (the grounding_check/metric_reconcile
tab-authoritative pattern — issue #115; the module-local _STATE map is a
fallback only). No filesystem, network or shell I/O, no code execution: a URL
is parsed for display only, never fetched. Stdlib json/re/datetime only; no new
shared helper (reuses apps/_lib/interface and apps/_lib/output).
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "temporal_audit"
_OPS = {"audit", "set_sources", "set_claims", "clear"}
_CUED_BAD = {"stale", "undated", "conflicting"}

_DEFAULT_MAX_AGE_DAYS = 365
_DEFAULT_MAX_CLAIMS = 20
_DEFAULT_MAX_SOURCES = 40
_DEFAULT_MAX_ROWS = 20
_DEFAULT_MAX_CHARS = 300

_HARD_MAX_AGE_DAYS = 3650
_HARD_MAX_CLAIMS = 50
_HARD_MAX_SOURCES = 100
_HARD_MAX_ROWS = 50
_HARD_MAX_CHARS = 1000

_INPUT_LIST_CAP = 200        # hard cap on JSON list length before slicing
_SOURCE_REF_CAP = 20         # cap on source ids cited by a single claim
_CUE_CAP = 3                 # max cue phrases retained per claim
_KEYWORDS_CAP = 8            # max non-stopword tokens in a refresh query
_DATE_DISPLAY_CAP = 6        # max cited dates shown in a row
_ID_CAP = 80
_FUTURE_SLACK_DAYS = 31      # a source later than as_of + slack is conflicting
_SPAN_DAYS = 730             # cited dates spanning > ~2 years are conflicting
_ROW_LINES = 12              # audit rows shown in the interface
_INTERFACE_LINES = 50

_DATE_RE = re.compile(r"^(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?$")
_CUE_RE = re.compile(
    r"\b(?:current(?:ly)?|latest|newest|as\s+of\s+(?:19|20)\d{2}"
    r"|today|now|recent(?:ly)?|still|up\s+to\s+date)\b",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[a-z0-9][a-z0-9_.-]*")
_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "do",
    "does", "for", "from", "had", "has", "have", "in", "is", "it", "its",
    "of", "on", "or", "that", "the", "these", "this", "those", "to", "was",
    "were", "with",
})

_EMPTY_HINT = (
    'Not executed yet. Run execute with {"op":"set_sources",'
    '"sources":[{"id":"s1","published":"2019-05-01"}]}.'
)

# Fallback only; tab state (audit_state param / own tab) is authoritative.
_STATE: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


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


def _parse_date(raw):
    """Return (date|None, error). Empty -> (None, ''); invalid -> (None, msg)."""
    if raw in (None, ""):
        return None, ""
    s = str(raw).strip()
    m = _DATE_RE.match(s)
    if not m:
        return None, f"invalid date {s!r} (want YYYY|YYYY-MM|YYYY-MM-DD)"
    try:
        return date(int(m.group(1)), int(m.group(2) or 1), int(m.group(3) or 1)), ""
    except ValueError:
        return None, f"invalid date {s!r}"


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


def _detect_cues(text: str) -> list[str]:
    out: list[str] = []
    for match in _CUE_RE.finditer(text):
        cue = " ".join(match.group(0).lower().split())
        if cue and cue not in out:
            out.append(cue)
        if len(out) >= _CUE_CAP:
            break
    return out


def _keywords(text: str, max_words: int = _KEYWORDS_CAP) -> list[str]:
    out: list[str] = []
    for word in _WORD_RE.findall(text.lower()):
        if word in _STOPWORDS or len(word) < 2 or word in out:
            continue
        out.append(word)
        if len(out) >= max_words:
            break
    return out


def _refresh_sketch(row: dict, as_of: str, max_chars: int):
    words = _keywords(row.get("text", ""))
    query = " ".join(words) if words else "claim"
    if as_of:
        query += " " + as_of[:4]
    query += " latest status"
    raw = json.dumps({"op": "add_query", "query": query}, ensure_ascii=False)
    out, tr, _total = truncate_text(raw, max_chars=max_chars, marker="")
    return out, bool(tr)


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "sources": [], "claims": [],
        "source_count": 0, "claim_count": 0, "cued_count": 0,
        "fresh_count": 0, "stale_count": 0, "undated_count": 0,
        "conflicting_count": 0, "dirty": False, "as_of": "",
        "rows": [], "refresh_params": "", "truncated": False,
    }


def _state_sources(state: dict) -> list[dict]:
    rows = state.get("sources") if isinstance(state.get("sources"), list) else []
    return [dict(r) for r in rows if isinstance(r, dict)]


def _state_claims(state: dict) -> list[dict]:
    rows = state.get("claims") if isinstance(state.get("claims"), list) else []
    return [dict(r) for r in rows if isinstance(r, dict)]


def _normalize_sources(raw, max_sources: int, max_chars: int):
    """Return (sources|None, error, char_truncated)."""
    data, err = _as_list(raw)
    if err:
        return None, f"sources {err}", False
    if not data:
        return None, "sources must be a non-empty JSON array", False
    if len(data) > _INPUT_LIST_CAP:
        return None, f"sources has {len(data)} rows (max {_INPUT_LIST_CAP})", False
    out: list[dict] = []
    by_id: dict[str, int] = {}
    char_tr = False
    for idx, item in enumerate(data[:max_sources], 1):
        if not isinstance(item, dict):
            return None, f"source #{idx} must be an object", False
        sid, t1 = _cap_ex(item.get("id"), _ID_CAP)
        if not sid:
            return None, f"source #{idx} needs a non-empty id", False
        pub, e1 = _parse_date(item.get("published"))
        ret, e2 = _parse_date(item.get("retrieved"))
        if e1:
            return None, f"source #{idx} published: {e1}", False
        if e2:
            return None, f"source #{idx} retrieved: {e2}", False
        url, t2 = _cap_ex(item.get("url"), max_chars)
        char_tr = char_tr or t1 or t2
        effective = pub or ret
        row = {
            "id": sid,
            "published": pub.isoformat() if pub else "",
            "retrieved": ret.isoformat() if ret else "",
            "date": effective.isoformat() if effective else "",
            "url": url,  # display only — never fetched
        }
        if sid in by_id:
            out[by_id[sid]] = row
        else:
            by_id[sid] = len(out)
            out.append(row)
    return out, "", bool(char_tr or len(data) > max_sources)


def _normalize_claims(raw, max_claims: int, max_chars: int):
    """Return (claims|None, error, char_truncated)."""
    data, err = _as_list(raw)
    if err:
        return None, f"claims {err}", False
    if not data:
        return None, "claims must be a non-empty JSON array", False
    if len(data) > _INPUT_LIST_CAP:
        return None, f"claims has {len(data)} rows (max {_INPUT_LIST_CAP})", False
    out: list[dict] = []
    char_tr = False
    for idx, item in enumerate(data[:max_claims], 1):
        if not isinstance(item, dict):
            return None, f"claim #{idx} must be an object", False
        text, t1 = _cap_ex(item.get("text"), max_chars)
        if not text:
            return None, f"claim #{idx} needs a non-empty text", False
        refs = item.get("sources")
        if not isinstance(refs, list) or not refs:
            return None, f"claim #{idx} needs a non-empty sources list", False
        sids: list[str] = []
        for ref in refs[:_SOURCE_REF_CAP]:
            sid, t2 = _cap_ex(ref, _ID_CAP)
            char_tr = char_tr or t2
            if sid and sid not in sids:
                sids.append(sid)
        if not sids:
            return None, f"claim #{idx} needs at least one source id", False
        cdate, cerr = _parse_date(item.get("as_of"))
        if cerr:
            return None, f"claim #{idx} as_of: {cerr}", False
        char_tr = char_tr or t1
        out.append({
            "text": text, "sources": sids,
            "as_of": cdate.isoformat() if cdate else "",
        })
    return out, "", bool(char_tr or len(data) > max_claims)


def _audit(sources: list[dict], claims: list[dict], as_of,
           max_age_days: int, max_rows: int, max_chars: int):
    """Return (rows, counts, refresh_params, truncated)."""
    by_id = {s["id"]: s for s in sources}
    rows: list[dict] = []
    counts = {"cued": 0, "fresh": 0, "stale": 0, "undated": 0, "conflicting": 0}
    truncated = False

    for idx, claim in enumerate(claims, 1):
        cues = _detect_cues(claim["text"])
        cue = ""
        if cues:
            counts["cued"] += 1
            cue = "/".join(cues)

        dates: list[str] = []
        verdict = "no_cue"
        reason = "no temporal cue"
        if cues:
            seen = set()
            for sid in claim["sources"]:
                src = by_id.get(sid)
                if src and src.get("date") and src["date"] not in seen:
                    seen.add(src["date"])
            dates = sorted(seen)

            claim_as_of, _ = _parse_date(claim.get("as_of"))
            ref = claim_as_of or as_of
            if not dates:
                verdict = "undated"
                reason = "no dated cited source"
            else:
                span = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days
                if ref is not None:
                    future = [d for d in dates if date.fromisoformat(d) > ref + timedelta(days=_FUTURE_SLACK_DAYS)]
                else:
                    future = []
                if future:
                    verdict = "conflicting"
                    reason = f"cited source dated after as_of ({future[0]})"
                elif span > _SPAN_DAYS:
                    verdict = "conflicting"
                    reason = f"cited dates span {span}d (> {_SPAN_DAYS}d)"
                elif ref is not None and all(
                    (ref - date.fromisoformat(d)).days > max_age_days for d in dates
                ):
                    verdict = "stale"
                    reason = f"all cited sources older than {max_age_days}d before as_of"
                else:
                    verdict = "fresh"
                    reason = (
                        "cited sources within freshness window" if ref is not None
                        else "no as_of; cited dates mutually consistent"
                    )
            counts[verdict] += 1

        rows.append({
            "claim_index": idx,
            "text": _cap(claim["text"], max_chars),
            "cue": cue,
            "source_dates": dates[:_DATE_DISPLAY_CAP],
            "verdict": verdict,
            "reason": _cap(reason, max_chars),
        })

    if len(rows) > max_rows:
        rows = rows[:max_rows]
        truncated = True

    as_of_str = as_of.isoformat() if as_of else ""
    refresh_params = ""
    for row in rows:
        if row["verdict"] in ("stale", "undated"):
            refresh_params, tr = _refresh_sketch(row, as_of_str, max_chars)
            truncated = truncated or tr
            break
    return rows, counts, refresh_params, truncated


def _result_base(op: str, state: dict, summary: str) -> dict:
    result = {
        "success": True, "op": op,
        "as_of": state.get("as_of", ""),
        "dirty": bool(state.get("dirty")),
        "claim_count": state.get("claim_count", 0),
        "cued_count": state.get("cued_count", 0),
        "fresh_count": state.get("fresh_count", 0),
        "stale_count": state.get("stale_count", 0),
        "undated_count": state.get("undated_count", 0),
        "conflicting_count": state.get("conflicting_count", 0),
        "rows": state.get("rows", []),
        "refresh_params": state.get("refresh_params", ""),
        "truncated": bool(state.get("truncated")),
        "past_action_summary": summary,
    }
    return result


def execute_temporal_audit(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}

    op = str(params.get("op") or "audit").strip().lower()
    max_age_days, ok1 = _parse_cap(
        params.get("max_age_days", config.get("max_age_days", _DEFAULT_MAX_AGE_DAYS)),
        _DEFAULT_MAX_AGE_DAYS, 1, _HARD_MAX_AGE_DAYS,
    )
    max_claims, ok2 = _parse_cap(
        params.get("max_claims", _DEFAULT_MAX_CLAIMS),
        _DEFAULT_MAX_CLAIMS, 1, _HARD_MAX_CLAIMS,
    )
    max_sources, ok3 = _parse_cap(
        params.get("max_sources", _DEFAULT_MAX_SOURCES),
        _DEFAULT_MAX_SOURCES, 1, _HARD_MAX_SOURCES,
    )
    max_rows, ok4 = _parse_cap(
        params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
        _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS,
    )
    max_chars, ok5 = _parse_cap(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )

    error = ""
    if op not in _OPS:
        error = f"Unknown op: {op}"
    elif not (ok1 and ok2 and ok3 and ok4 and ok5):
        error = ("max_age_days/max_claims/max_sources/max_rows/max_chars "
                 "must be integers in range")

    if not error and op == "clear":
        empty = _empty_state()
        result = _result_base("clear", empty, "temporal_audit: cleared")
        result["_state"] = empty
        return result

    # question_as_of is per-question and never cached: omitted means derive the
    # as-of from the latest cited source date on every audit (SPEC step 8).
    qao = params.get("question_as_of", "")
    as_of, derr = _parse_date(qao)
    if derr:
        error = derr

    sources = _state_sources(state)
    claims = _state_claims(state)
    char_tr = False
    if not error and "sources" in params and params.get("sources") not in (None, ""):
        sources, serr, str1 = _normalize_sources(params["sources"], max_sources, max_chars)
        char_tr = char_tr or str1
        if serr:
            error = serr
    if not error and "claims" in params and params.get("claims") not in (None, ""):
        claims, cerr, str2 = _normalize_claims(params["claims"], max_claims, max_chars)
        char_tr = char_tr or str2
        if cerr:
            error = cerr

    if not error and op == "set_sources":
        if "sources" not in params or params.get("sources") in (None, ""):
            error = "sources is required for op=set_sources"
        else:
            nxt = dict(state)
            nxt.update({
                "has_executed": True, "last_op": "set_sources", "last_error": "",
                "sources": sources,
                "source_count": len(sources), "claim_count": len(claims),
                "cued_count": 0, "fresh_count": 0, "stale_count": 0,
                "undated_count": 0, "conflicting_count": 0, "dirty": False,
                "as_of": "", "rows": [], "refresh_params": "",
                "truncated": bool(char_tr),
            })
            result = _result_base("set_sources", nxt, f"temporal_audit: sources={len(sources)}")
            result["source_count"] = len(sources)
            result["_state"] = nxt
            return result

    if not error and op == "set_claims":
        if "claims" not in params or params.get("claims") in (None, ""):
            error = "claims is required for op=set_claims"
        else:
            nxt = dict(state)
            nxt.update({
                "has_executed": True, "last_op": "set_claims", "last_error": "",
                "claims": claims,
                "source_count": len(sources), "claim_count": len(claims),
                "cued_count": 0, "fresh_count": 0, "stale_count": 0,
                "undated_count": 0, "conflicting_count": 0, "dirty": False,
                "as_of": "", "rows": [], "refresh_params": "",
                "truncated": bool(char_tr),
            })
            result = _result_base("set_claims", nxt, f"temporal_audit: claims={len(claims)}")
            result["claim_count"] = len(claims)
            result["_state"] = nxt
            return result

    if not error and op == "audit":
        if not sources:
            error = "sources are required for audit (use op=set_sources or pass sources)"
        elif not claims:
            error = "claims are required for audit (use op=set_claims or pass claims)"

    rows: list[dict] = []
    counts = {"cued": 0, "fresh": 0, "stale": 0, "undated": 0, "conflicting": 0}
    refresh_params = ""
    truncated = bool(char_tr)

    if not error:
        if as_of is None:
            derived = [date.fromisoformat(s["date"]) for s in sources if s.get("date")]
            if derived:
                as_of = max(derived)
        rows, counts, refresh_params, tr = _audit(
            sources, claims, as_of, max_age_days, max_rows, max_chars,
        )
        truncated = truncated or tr
        dirty = any(r["verdict"] in _CUED_BAD for r in rows)
        nxt = dict(state)
        nxt.update({
            "has_executed": True, "last_op": "audit", "last_error": "",
            "sources": sources, "claims": claims,
            "source_count": len(sources), "claim_count": len(claims),
            "cued_count": counts["cued"], "fresh_count": counts["fresh"],
            "stale_count": counts["stale"], "undated_count": counts["undated"],
            "conflicting_count": counts["conflicting"], "dirty": dirty,
            "as_of": as_of.isoformat() if as_of else "",
            "rows": rows, "refresh_params": refresh_params,
            "truncated": bool(truncated),
        })
        summary = (
            f"temporal_audit: dirty={'yes' if dirty else 'no'} "
            f"cued={counts['cued']} stale={counts['stale']} "
            f"undated={counts['undated']} conflict={counts['conflicting']}"
        )
        result = _result_base("audit", nxt, summary)
        result["_state"] = nxt
        return result

    failed = dict(state)
    failed.update({
        "has_executed": True, "last_op": op, "last_error": error,
        "truncated": bool(truncated),
    })
    return {
        "success": False, "op": op, "as_of": "", "dirty": False,
        "claim_count": 0, "cued_count": 0, "fresh_count": 0,
        "stale_count": 0, "undated_count": 0, "conflicting_count": 0,
        "rows": [], "refresh_params": "", "truncated": bool(truncated),
        "error": error, "past_action_summary": f"temporal_audit failed: {error}",
        "_state": failed,
    }


def generate_temporal_audit_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state_raw = params.get("audit_state")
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
            "refresh_params": state.get("refresh_params", ""),
        }

    request_lines = [
        f"  As of: {state.get('as_of') or '-'}  "
        f"Claims: {state.get('claim_count', 0)}  "
        f"Cued: {state.get('cued_count', 0)}  "
        f"Fresh: {state.get('fresh_count', 0)}  "
        f"Stale: {state.get('stale_count', 0)}  "
        f"Undated: {state.get('undated_count', 0)}  "
        f"Conflict: {state.get('conflicting_count', 0)}  "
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
            lines.append(
                f"  [{i}] {row.get('verdict', '?')} cue={row.get('cue') or '-'} "
                f"dates={','.join(row.get('source_dates', [])) or '-'} "
                f"— {row.get('reason', '')}"
            )
        if len(rows) > _ROW_LINES:
            lines.append(f"  ... ({len(rows) - _ROW_LINES} more rows)")
        if res.get("refresh_params"):
            lines.append("  Next: " + _cap(res["refresh_params"], 400))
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
        if isinstance(params, dict) and isinstance(params.get("audit_state"), dict):
            return params["audit_state"]
    return {}


class TemporalAuditHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_temporal_audit_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("audit_state")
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
        if not state:
            state = _STATE.get(key, {})

        result = execute_temporal_audit(params, config=config, state=state)
        new_state = result.pop("_state", {})

        # Only adopt returned state when the op succeeded; errors leave the
        # authoritative tab state untouched (clean failure semantics).
        if result.get("success"):
            _STATE[key] = dict(new_state)
        else:
            new_state = dict(state)
            new_state["has_executed"] = True
            new_state["last_error"] = result.get("error", "")

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "audit_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"temporal_audit: {result.get('op', 'audit')}"
        )
