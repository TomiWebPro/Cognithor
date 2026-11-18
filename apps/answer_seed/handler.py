"""Deterministic verdict-to-answer_draft seed adapter held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. A capped
registry of claim_verdict-shaped rows is registered with op=add (or seeded
inline with op=build), and op=build maps it into numbered sources + cited
claims with ready-to-paste answer_draft / answer_review params. The registry
and last result are echoed to this app's own tab via _update_tabs under the
same _tab_label so they survive the per-turn context rebuild (the
grounding_check/claim_cluster tab-authoritative pattern — issue #115; the
module-local _STATE map is a fallback only). No filesystem, network or shell
I/O, no code execution, no regex from input and no writes to any other tab.
Stdlib json/urllib.parse only; no new shared helper.
"""
from __future__ import annotations

import json
import urllib.parse
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "answer_seed"
_OPS = {"build", "add", "list", "clear"}
_VERDICTS = {"supported", "refuted", "uncertain"}
_INCLUDES = {"supported", "non_uncertain", "all"}

_DEFAULT_INCLUDE = "supported"
_DEFAULT_DEDUPE = True
_DEFAULT_MAX_CLAIMS = 20
_DEFAULT_MAX_SOURCES = 20
_DEFAULT_MAX_CITATIONS = 4
_DEFAULT_MAX_CHARS = 300

_HARD_MAX_CLAIMS = 50
_HARD_MAX_SOURCES = 50
_HARD_MAX_CITATIONS = 10
_HARD_MAX_CHARS = 1000
_INPUT_VERDICT_CAP = 200          # hard cap on JSON list length before slicing
_NAME_CAP = 120
_STANCE_CAP = 40
_INTERFACE_LINES = 50

# Query keys dropped when canonicalizing a source URL (the spec's
# "https://www.example.org/a?utm=x#top" must dedupe to "https://example.org/a").
_TRACKING_KEYS = frozenset({
    "fbclid", "gclid", "gbraid", "wbraid", "mc_cid", "mc_eid", "ref",
    "ref_src", "aff_id", "affiliate_id", "spm", "igshid",
})

_EMPTY_HINT = (
    'Not executed yet. Run execute with {"verdicts_json":'
    '"[{\\"claim\\":\\"...\\",\\"verdict\\":\\"supported\\",'
    '\\"citations\\":[{\\"source\\":\\"https://example.org/a\\"}]}]"}.'
)

# Fallback only; tab state (verdicts_state param / own tab) is authoritative.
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


def _parse_bool(value, default: bool):
    if value is None or value == "":
        return default, True
    if isinstance(value, bool):
        return value, True
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True, True
        if s in ("0", "false", "no", "off"):
            return False, True
    return default, False


def _looks_url(value: str) -> bool:
    return "://" in value or value.lower().startswith("www.")


def _canon_url(raw: str) -> str:
    """Lowercased scheme/host/path, no www./fragment/tracking params."""
    try:
        candidate = raw if "://" in raw else "http://" + raw
        parsed = urllib.parse.urlparse(candidate)
    except Exception:
        return " ".join(raw.lower().split())
    scheme = (parsed.scheme or "http").lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    path = (parsed.path or "").rstrip("/")
    pairs = []
    try:
        for key, val in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
            k = key.lower()
            # Bare "utm" (the spec's "?utm=x" example) and utm_* are both tracking.
            if k == "utm" or k.startswith("utm_") or k in _TRACKING_KEYS:
                continue
            pairs.append((k, val.lower()))
        query = urllib.parse.urlencode(sorted(pairs))
    except Exception:
        query = ""
    return f"{scheme}://{host}{path}" + (f"?{query}" if query else "")


def _source_info(citation: dict, max_chars: int):
    """Return (canonical_key, url_display, title_display); empty key = unresolved."""
    if not isinstance(citation, dict):
        citation = {"source": _cap(citation, max_chars)}
    url = _cap(citation.get("url"), max_chars)
    source = _cap(citation.get("source"), max_chars)
    title = _cap(citation.get("title"), max_chars)

    key_src = ""
    if url and _looks_url(url):
        key_src = url
    elif source and _looks_url(source):
        key_src = source
    elif source:
        key_src = source
    elif title and _looks_url(title):
        key_src = title
    elif title:
        key_src = title
    if not key_src:
        return "", "", ""

    if _looks_url(key_src):
        key = _canon_url(key_src)
        url_disp = url or (source if _looks_url(source) else "") or key_src
        title_disp = title or (source if not _looks_url(source) else "") or url_disp
    else:
        key = " ".join(key_src.lower().split())
        url_disp = url if _looks_url(url) else ""
        title_disp = title or (source if not _looks_url(source) else "") or url_disp
    return key, url_disp, title_disp


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "title": "", "verdicts": [], "verdict_count": 0,
        "sources": [], "claims": [], "seed_params": {}, "review_params": {},
        "included_count": 0, "dropped": [], "unresolved": [],
        "source_count": 0, "coverage": "", "ready": False, "truncated": False,
    }


def _state_verdicts(state: dict) -> list[dict]:
    rows = state.get("verdicts") if isinstance(state.get("verdicts"), list) else []
    return [dict(r) for r in rows if isinstance(r, dict)]


def _normalize_rows(raw, max_chars: int):
    """Return (rows, error, char_truncated) from a JSON list of verdict rows."""
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return None, "verdicts_json must be a valid JSON array of verdict objects", False
    if not isinstance(data, list):
        return None, "verdicts_json must be a JSON array of verdict objects", False
    if len(data) > _INPUT_VERDICT_CAP:
        return None, f"verdicts_json has {len(data)} rows (max {_INPUT_VERDICT_CAP})", False

    rows = []
    char_tr = False
    for item in data:
        if not isinstance(item, dict):
            return None, "each verdict must be an object", False
        claim, c1 = _cap_ex(item.get("claim") or item.get("text"), max_chars)
        name, c2 = _cap_ex(item.get("name") or item.get("id"), _NAME_CAP)
        if not claim:
            return None, "each verdict needs a non-empty claim or text", False
        verdict = str(item.get("verdict") or "").strip().lower()
        ready_flag = item.get("ready") if isinstance(item.get("ready"), bool) else False
        char_tr = char_tr or c1 or c2

        cites = []
        cites_raw = item.get("citations")
        if isinstance(cites_raw, list):
            for c in cites_raw[:_HARD_MAX_CITATIONS]:
                if isinstance(c, dict):
                    src, s1 = _cap_ex(c.get("source"), max_chars)
                    url, s2 = _cap_ex(c.get("url"), max_chars)
                    ttl, s3 = _cap_ex(c.get("title"), max_chars)
                    stc, s4 = _cap_ex(c.get("stance"), _STANCE_CAP)
                    char_tr = char_tr or s1 or s2 or s3 or s4
                    cites.append({"source": src, "url": url, "title": ttl, "stance": stc})
                else:
                    val, s5 = _cap_ex(c, max_chars)
                    char_tr = char_tr or s5
                    cites.append({"source": val, "url": "", "title": "", "stance": ""})
        rows.append({
            "name": name, "claim": claim, "verdict": verdict,
            "ready": ready_flag, "citations": cites,
        })
    return rows, "", bool(char_tr)


def _build_seed(rows: list[dict], title: str, include: str, dedupe: bool,
                max_claims: int, max_sources: int, max_citations: int,
                max_chars: int):
    """Return the seed fields dict for the given registry rows."""
    sources: list[dict] = []
    by_key: dict[str, str] = {}
    claims: list[dict] = []
    dropped: list[dict] = []
    unresolved: list[str] = []
    included_verdicts: list[str] = []
    truncated = False

    def ensure_source(citation: dict) -> Optional[str]:
        nonlocal truncated
        key, url, ttl = _source_info(citation, max_chars)
        if not key:
            raw = ""
            if isinstance(citation, dict):
                raw = citation.get("source") or citation.get("url") or citation.get("title") or ""
            unresolved.append(_cap(raw or "(empty)", max_chars))
            return None
        if dedupe and key in by_key:
            return by_key[key]
        if len(sources) >= max_sources:
            truncated = True
            return None
        sid = f"S{len(sources) + 1}"
        sources.append({"id": sid, "url": url, "title": ttl or url or sid})
        if dedupe:
            by_key[key] = sid
        return sid

    for row in rows[:max_claims]:
        verdict = row.get("verdict", "")
        if verdict not in _VERDICTS:
            dropped.append({"name": row.get("name", ""), "reason": "unknown_verdict"})
            continue
        if include == "supported" and verdict != "supported":
            dropped.append({"name": row.get("name", ""), "reason": verdict})
            continue
        if include == "non_uncertain" and verdict == "uncertain":
            dropped.append({"name": row.get("name", ""), "reason": verdict})
            continue

        cites = row.get("citations") if isinstance(row.get("citations"), list) else []
        if len(cites) > max_citations:
            truncated = True
        sids: list[str] = []
        for cite in cites[:max_citations]:
            sid = ensure_source(cite)
            if sid and sid not in sids:
                sids.append(sid)
        if not sids:
            dropped.append({"name": row.get("name", ""), "reason": "no_citation"})
            continue

        claims.append({"text": row.get("claim", ""), "source_ids": sids})
        included_verdicts.append(verdict)

    if len(rows) > max_claims:
        truncated = True

    seed_params = {
        "op": "init", "title": title, "sources": sources, "claims": claims,
    }
    review_params = {
        "op": "review",
        "draft": [
            {
                "text": c["text"],
                "citations": [
                    int(sid[1:]) for sid in c["source_ids"]
                    if sid.startswith("S") and sid[1:].isdigit()
                ],
            }
            for c in claims
        ],
        "sources": [s["url"] or s["title"] for s in sources],
    }
    ready = (
        all(v == "supported" for v in included_verdicts)
        and all(c["source_ids"] for c in claims)
    )
    return {
        "sources": sources, "claims": claims, "seed_params": seed_params,
        "review_params": review_params, "included_count": len(claims),
        "dropped": dropped, "unresolved": unresolved,
        "source_count": len(sources),
        "coverage": f"cited={len(claims)} total={len(rows)}",
        "ready": bool(ready), "truncated": bool(truncated),
    }


def _result_base(op: str, title: str, seed: dict, verdicts: list[dict],
                 truncated: bool, summary: str) -> dict:
    return {
        "success": True, "op": op, "title": title,
        "sources": seed["sources"], "claims": seed["claims"],
        "seed_params": seed["seed_params"], "review_params": seed["review_params"],
        "included_count": seed["included_count"], "dropped": seed["dropped"],
        "unresolved": seed["unresolved"], "source_count": seed["source_count"],
        "coverage": seed["coverage"], "ready": seed["ready"],
        "truncated": bool(truncated),
        "past_action_summary": summary,
    }


def execute_answer_seed(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}

    op = str(params.get("op") or "build").strip().lower()
    include = str(params.get("include", config.get("include", _DEFAULT_INCLUDE)) or "").strip().lower()

    max_claims, ok1 = _parse_cap(
        params.get("max_claims", config.get("max_claims", _DEFAULT_MAX_CLAIMS)),
        _DEFAULT_MAX_CLAIMS, 1, _HARD_MAX_CLAIMS,
    )
    max_sources, ok2 = _parse_cap(
        params.get("max_sources", config.get("max_sources", _DEFAULT_MAX_SOURCES)),
        _DEFAULT_MAX_SOURCES, 1, _HARD_MAX_SOURCES,
    )
    max_citations, ok3 = _parse_cap(
        params.get("max_citations", config.get("max_citations", _DEFAULT_MAX_CITATIONS)),
        _DEFAULT_MAX_CITATIONS, 1, _HARD_MAX_CITATIONS,
    )
    max_chars, ok4 = _parse_cap(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    dedupe, ok5 = _parse_bool(
        params.get("dedupe", config.get("dedupe", _DEFAULT_DEDUPE)), _DEFAULT_DEDUPE,
    )

    error = ""
    if op not in _OPS:
        error = f"Unknown op: {op}"
    elif include not in _INCLUDES:
        error = f"Unknown include: {include} (want supported|non_uncertain|all)"
    elif not (ok1 and ok2 and ok3 and ok4):
        error = "max_claims/max_sources/max_citations/max_chars must be integers in range"
    elif not ok5:
        error = "dedupe must be a boolean"

    title = _cap(
        params.get("title") if "title" in params else state.get("title", ""),
        _DEFAULT_MAX_CHARS if error else max_chars,
    )
    verdicts = _state_verdicts(state)
    raw = params.get("verdicts_json")
    seed = _build_seed([], "", include, dedupe, max_claims, max_sources, max_citations, max_chars)
    truncated = False

    if not error and op == "clear":
        empty = _empty_state()
        result = _result_base("clear", "", seed, [], False, "answer_seed: cleared")
        result["verdicts"] = []
        result["_state"] = empty
        return result

    if not error and op == "list":
        rows = []
        for v in verdicts[:max_claims]:
            cites = v.get("citations") if isinstance(v.get("citations"), list) else []
            rows.append({
                "name": v.get("name", ""), "verdict": v.get("verdict", ""),
                "citations": cites[:max_citations],
            })
        result = {
            "success": True, "op": "list", "verdicts": rows,
            "truncated": len(verdicts) > max_claims,
            "past_action_summary": f"answer_seed: listed {len(rows)} verdicts",
        }
        next_state = dict(state)
        next_state.update({
            "has_executed": True, "last_op": "list", "last_error": "",
            "title": title, "verdicts": verdicts, "verdict_count": len(verdicts),
        })
        result["_state"] = next_state
        return result

    parsed_rows = None
    if not error and op in ("add", "build") and raw not in (None, ""):
        parsed_rows, perr, ptr = _normalize_rows(raw, max_chars)
        if perr:
            error = perr
        else:
            truncated = truncated or ptr

    if not error and op == "add":
        if parsed_rows is None:
            error = "verdicts_json is required for op=add"
        else:
            by_name = {v.get("name", ""): v for v in verdicts}
            for row in parsed_rows:
                by_name[row.get("name", "") or f"v{len(by_name) + 1}"] = row
            verdicts = sorted(by_name.values(), key=lambda v: v.get("name", ""))
            if len(verdicts) > _INPUT_VERDICT_CAP:
                verdicts = verdicts[-_INPUT_VERDICT_CAP:]
                truncated = True
            result = _result_base(
                "add", title, seed, verdicts, truncated,
                f"answer_seed: verdicts={len(verdicts)} added",
            )
            result["verdicts"] = verdicts
            result["verdict_count"] = len(verdicts)
            next_state = dict(state)
            next_state.update({
                "has_executed": True, "last_op": "add", "last_error": "",
                "title": title, "verdicts": verdicts,
                "verdict_count": len(verdicts), "truncated": bool(truncated),
            })
            result["_state"] = next_state
            return result

    if not error and op == "build":
        if parsed_rows is not None:
            verdicts = parsed_rows
        seed = _build_seed(
            verdicts, title, include, dedupe,
            max_claims, max_sources, max_citations, max_chars,
        )
        truncated = truncated or seed["truncated"]
        summary = (
            f"answer_seed: claims={seed['included_count']} "
            f"sources={seed['source_count']} dropped={len(seed['dropped'])} "
            f"ready={'yes' if seed['ready'] else 'no'}"
        )
        result = _result_base("build", title, seed, verdicts, truncated, summary)
        result["verdict_count"] = len(verdicts)
        next_state = dict(state)
        next_state.update({
            "has_executed": True, "last_op": "build", "last_error": "",
            "title": title, "verdicts": verdicts, "verdict_count": len(verdicts),
            "sources": seed["sources"], "claims": seed["claims"],
            "seed_params": seed["seed_params"], "review_params": seed["review_params"],
            "included_count": seed["included_count"], "dropped": seed["dropped"],
            "unresolved": seed["unresolved"], "source_count": seed["source_count"],
            "coverage": seed["coverage"], "ready": seed["ready"],
            "truncated": bool(truncated),
        })
        result["_state"] = next_state
        return result

    failed_state = dict(state)
    failed_state.update({
        "has_executed": True, "last_op": op, "last_error": error,
        "title": title, "verdicts": verdicts, "verdict_count": len(verdicts),
        "truncated": bool(truncated),
    })
    return {
        "success": False, "op": op, "title": title, "error": error,
        "sources": [], "claims": [], "seed_params": {}, "review_params": {},
        "included_count": 0, "dropped": [], "unresolved": [],
        "source_count": 0, "coverage": "", "ready": False,
        "truncated": bool(truncated), "verdicts": [],
        "past_action_summary": f"answer_seed failed: {error}",
        "_state": failed_state,
    }


def generate_answer_seed_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state_raw = params.get("verdicts_state")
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
            "title": state.get("title", ""),
            "included_count": state.get("included_count", 0),
            "source_count": state.get("source_count", 0),
            "sources": state.get("sources", []),
            "claims": state.get("claims", []),
            "dropped": state.get("dropped", []),
            "unresolved": state.get("unresolved", []),
            "seed_params": state.get("seed_params", {}),
        }

    ready = bool(state.get("ready"))
    request_lines = [
        f"  Title: {_cap(state.get('title', ''), 120)}  "
        f"Claims: {state.get('included_count', 0)}  "
        f"Sources: {state.get('source_count', 0)}  "
        f"Dropped: {len(state.get('dropped', []))}  "
        f"Ready: {'yes' if ready else 'no'}",
    ]
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(res: dict):
        lines = []
        sources = res.get("sources") if isinstance(res.get("sources"), list) else []
        if sources:
            for s in sources[:10]:
                if isinstance(s, dict):
                    lines.append(
                        f"  {s.get('id', '?')} {_cap(s.get('url') or s.get('title') or '', 120)}"
                    )
        claims = res.get("claims") if isinstance(res.get("claims"), list) else []
        if claims:
            for c in claims[:12]:
                if isinstance(c, dict):
                    sids = c.get("source_ids") if isinstance(c.get("source_ids"), list) else []
                    lines.append(
                        f"  {_cap(c.get('text', ''), 120)} -> {','.join(str(x) for x in sids)}"
                    )
        dropped = res.get("dropped") if isinstance(res.get("dropped"), list) else []
        for d in dropped[:6]:
            if isinstance(d, dict):
                lines.append(f"  Dropped: {_cap(d.get('name', ''), 60)} ({d.get('reason', '?')})")
        unresolved = res.get("unresolved") if isinstance(res.get("unresolved"), list) else []
        if unresolved:
            lines.append(f"  Unresolved: {len(unresolved)} citation ref(s)")
        seed_params = res.get("seed_params")
        if isinstance(seed_params, dict) and seed_params:
            lines.append("  Next: " + _cap(
                json.dumps(seed_params, ensure_ascii=False), 400,
            ))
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
        if isinstance(params, dict) and isinstance(params.get("verdicts_state"), dict):
            return params["verdicts_state"]
    return {}


class AnswerSeedHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_answer_seed_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("verdicts_state")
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

        result = execute_answer_seed(params, config=config, state=state)
        new_state = result.pop("_state", {})
        _STATE[key] = dict(new_state)

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "verdicts_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"answer_seed: {result.get('op', 'build')}"
        )
