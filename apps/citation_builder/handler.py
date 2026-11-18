"""Deterministic, offline reference-list / citation-map builder.

Extension-only: imports are limited to AppHandler + apps._lib.*. Given a capped
sources_json list and an optional claims_json list it normalizes and dedupes
sources, assigns stable [n] numbers by first claim use (or first appearance),
resolves each claim to sources via explicit source_ids or a documented
token-overlap heuristic, and emits capped references/citations/quality rows, a
refs_block and ready-to-paste handoff params. URL values are strings to
normalize only — they are never fetched.

State (named bibliographies + last report) lives in this app's own tab via
_update_tabs (tab-authoritative — issue #115); the module-local _STATE map is a
fallback only; ``state_json`` is an explicit seed/transplant for self-tab
read-back (fetch_queue pattern). No filesystem, network or shell I/O, no code
execution and no writes to another tab: handoffs carry params only, never run
another app. Stdlib json/re/collections/urllib.parse only; no new helper needed
(reuses interface/output).
"""
from __future__ import annotations

import json
import re
import urllib.parse
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "citation_builder"
_OPS = {"build", "list", "clear"}
_STYLES = {"numbered", "footnote", "author_date"}
_DEDUPE_KEYS = {"url", "title", "id"}

_DEFAULT_MIN_OVERLAP = 2
_HARD_MAX_MIN_OVERLAP = 6
_DEFAULT_MAX_SOURCES = 20
_HARD_MAX_SOURCES = 40
_DEFAULT_MAX_CLAIMS = 20
_HARD_MAX_CLAIMS = 40
_DEFAULT_MAX_REFS = 20
_HARD_MAX_REFS = 40
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_CHARS = 500
_DEFAULT_STRIP = "utm_source,utm_medium,utm_campaign,utm_term,utm_content,#"

_INPUT_SOURCE_CAP = 80         # hard cap on supplied sources before slicing
_INPUT_CLAIM_CAP = 80           # hard cap on supplied claims before slicing
_MAX_STATE_CHARS = 5000        # cap on the emitted state_json registry
_MAX_BIBS = 12                 # cap on named bibliographies kept in state
_HANDOFF_CHARS = 1400          # cap on each emitted params JSON
_ID_CAP = 80
_TITLE_CAP = 400
_URL_CAP = 500
_INTERFACE_LINES = 50

_WS_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[a-z0-9]+")
_TOKEN_RE = re.compile(r"[a-z]{4,}")
_STOPWORDS = {
    "that", "this", "with", "from", "which", "there", "their", "about",
    "would", "these", "those", "have", "has", "had", "was", "were", "are",
}

_EMPTY_HINT = (
    'Not executed yet. Run execute with '
    '{"sources_json":[{"id":"s1","title":"Alpha","url":"https://ex.org/a"}],'
    '"claims_json":[{"id":"c1","text":"...","source_ids":["s1"]}]}.'
)

# Fallback only; tab state (bib_state param / own tab) is authoritative.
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


def _strip_set(strip_params: str) -> set[str]:
    out = set()
    for part in str(strip_params or "").split(","):
        key = part.strip().lower()
        if key and key != "#":
            out.add(key)
    return out


def _norm_title(value) -> str:
    return _WS_RE.sub(" ", str(value or "").strip().lower()).strip(" \t-_.,;:/\\|")


def _canonical_url(value, strip: set[str]) -> str:
    try:
        parts = urllib.parse.urlsplit(str(value or "").strip())
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https"):
            return ""
        host = (parts.hostname or "").lower().rstrip(".")
        if not host:
            return ""
        pairs = [
            (k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
            if k.lower() not in strip and not k.lower().startswith("utm_")
        ]
        query = urllib.parse.urlencode(pairs)
        path = (parts.path or "").rstrip("/")
        netloc = host
        try:
            port = parts.port
        except ValueError:
            return ""
        if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
            netloc = f"{host}:{port}"
        norm = f"{scheme}://{netloc}{path}"
        out = f"{norm}?{query}" if query else norm
        return out[:_URL_CAP]
    except (ValueError, TypeError):
        return ""


def _tokens(text) -> set[str]:
    return {
        t for t in _TOKEN_RE.findall(str(text or "").lower())
        if t not in _STOPWORDS
    }


def _dedupe_key(src: dict, dedupe_by: str, strip: set[str]) -> str:
    """Return a normalized key, or '' when no usable identity exists."""
    sid = _norm_title(src.get("id"))
    title = _norm_title(src.get("title"))
    url = _canonical_url(src.get("url"), strip)
    if dedupe_by == "id":
        if sid:
            return "id:" + sid
        return ("url:" + url) if url else (("title:" + title) if title else "")
    if dedupe_by == "title":
        if title:
            return "title:" + title
        return ("id:" + sid) if sid else (("url:" + url) if url else "")
    # default: url
    if url:
        return "url:" + url
    if title:
        return "title:" + title
    return ("id:" + sid) if sid else ""


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "bibs": {}, "last_name": "default", "source_count": 0,
        "claim_count": 0, "ref_count": 0, "cited_claim_count": 0,
        "uncited_count": 0, "unused_count": 0, "incomplete_count": 0,
        "ready": False, "references": [], "citations": [],
        "uncited_claims": [], "unused_sources": [], "incomplete": [],
        "refs_block": "", "draft_hint": "", "review_hint": "",
        "provenance_hint": "", "search_hint": "", "truncated": False,
    }


def _registry(state: dict):
    bibs = dict(list((state.get("bibs") or {}).items())[:_MAX_BIBS])
    obj = {"bibs": bibs, "last_name": state.get("last_name", "default")}
    text, tr, _total = truncate_text(
        json.dumps(obj, ensure_ascii=False), max_chars=_MAX_STATE_CHARS, marker="",
    )
    return text, bool(tr)


def _report_fields(state: dict) -> dict:
    keys = (
        "source_count", "claim_count", "ref_count", "cited_claim_count",
        "uncited_count", "unused_count", "incomplete_count", "ready",
        "references", "citations", "uncited_claims", "unused_sources",
        "incomplete", "refs_block", "draft_hint", "review_hint",
        "provenance_hint", "search_hint",
    )
    return {k: state.get(k) for k in keys}


def _result(state: dict, op: str, error: str = "") -> dict:
    summary = (
        f"citation_builder: {op} -> refs={state.get('ref_count', 0)} "
        f"claims={state.get('claim_count', 0)} "
        f"uncited={state.get('uncited_count', 0)} "
        f"ready={'yes' if state.get('ready') else 'no'}"
    )
    if error:
        summary = f"citation_builder failed: {error}"
    state_json, state_tr = _registry(state)
    truncated = bool(state.get("truncated")) or state_tr
    out = {
        "success": not error, "op": op, "error": error or None,
        "name": state.get("last_name", "default"),
        "truncated": truncated,
        "state_json": state_json,
        "past_action_summary": summary, "_state": state,
    }
    out.update(_report_fields(state))
    return out


def _failed(state: dict, op: str, err: str) -> dict:
    fresh = _empty_state()
    fresh.update({
        "has_executed": True, "last_op": op, "last_error": err,
        "bibs": dict((state.get("bibs") or {})),
        "last_name": state.get("last_name", "default"),
    })
    return _result(fresh, op, err)


def _handoff(obj, max_chars: int = _HANDOFF_CHARS):
    text, tr, _total = truncate_text(
        json.dumps(obj, ensure_ascii=False), max_chars=max_chars, marker="",
    )
    return text, bool(tr)


def _render_refs(refs: list[dict], style: str, max_chars: int) -> str:
    lines: list[str] = []
    for row in refs:
        n = row["n"]
        label = row["label"] or f"<missing title>"
        url = row["url"] or "<missing url>"
        date = row["date"] or "n.d."
        publisher = row["publisher"]
        if style == "footnote":
            head = f"[^{n}]"
        elif style == "author_date":
            head = f"{label} ({date})."
        else:
            head = f"[{n}]"
        body = f"{head} {label}."
        if publisher:
            body += f" {publisher}."
        if style != "author_date":
            body += f" {url} ({date})"
        else:
            body += f" {url}"
        lines.append(_cap(body, max_chars))
    return "\n".join(lines)


def _execute_build(params: dict, config: dict, state: dict, caps: dict,
                   name: str, style: str, dedupe_by: str, strip: set[str]) -> dict:
    max_sources = caps["max_sources"]
    max_claims = caps["max_claims"]
    max_refs = caps["max_refs"]
    max_chars = caps["max_chars"]
    min_overlap = caps["min_overlap"]

    sources_raw, err = _as_list(params.get("sources_json") or [])
    if err:
        return _failed(state, "build", f"sources_json {err}")
    claims_raw, err = _as_list(params.get("claims_json") or [])
    if err:
        return _failed(state, "build", f"claims_json {err}")
    if not sources_raw:
        return _failed(state, "build", "sources_json must not be empty")

    truncated = False
    if len(sources_raw) > _INPUT_SOURCE_CAP:
        sources_raw, truncated = sources_raw[:_INPUT_SOURCE_CAP], True
    if len(claims_raw) > _INPUT_CLAIM_CAP:
        claims_raw, truncated = claims_raw[:_INPUT_CLAIM_CAP], True

    # Decode + normalize + dedupe sources, keeping first occurrence.
    kept: list[dict] = []
    seen_keys: dict[str, int] = {}
    for idx, raw in enumerate(sources_raw):
        if not isinstance(raw, dict):
            continue
        sid = _cap(raw.get("id") or f"s{idx + 1}", _ID_CAP) or f"s{idx + 1}"
        title, ttr = _cap_ex(raw.get("title") or "", _TITLE_CAP)
        quote, qtr = _cap_ex(raw.get("quote") or "", _TITLE_CAP)
        truncated = truncated or ttr or qtr
        norm = {
            "id": sid, "title": title,
            "url": _cap(raw.get("url") or "", _URL_CAP),
            "publisher": _cap(raw.get("publisher") or "", max_chars),
            "date": _cap(raw.get("date") or "", 60),
            "type": _cap(raw.get("type") or "", 60),
            "quote": quote,
            "claim_ids": [],
        }
        if isinstance(raw.get("claim_ids"), list):
            norm["claim_ids"] = [_cap(x, _ID_CAP) for x in raw["claim_ids"] if isinstance(x, (str, int))]
        key = _dedupe_key(norm, dedupe_by, strip)
        if key and key in seen_keys:
            kept[seen_keys[key]]["claim_ids"].extend(norm["claim_ids"])
            continue
        if key:
            seen_keys[key] = len(kept)
        kept.append(norm)
        if len(kept) >= max_sources:
            truncated = truncated or len(sources_raw) > max_sources
            break
    truncated = truncated or len(sources_raw) > max_sources

    if not kept:
        return _failed(state, "build", "sources_json has no usable source")

    by_id = {s["id"]: i for i, s in enumerate(kept)}
    for key, i in seen_keys.items():
        by_id.setdefault(key, i)
        by_id.setdefault(key.split(":", 1)[-1], i)

    # Decode claims.
    claims: list[dict] = []
    for idx, raw in enumerate(claims_raw):
        if not isinstance(raw, dict):
            continue
        cid = _cap(raw.get("id") or f"c{idx + 1}", _ID_CAP) or f"c{idx + 1}"
        text, ttr = _cap_ex(raw.get("text") or "", max_chars)
        truncated = truncated or ttr
        ids = []
        if isinstance(raw.get("source_ids"), list):
            ids = [_cap(x, _ID_CAP) for x in raw["source_ids"] if isinstance(x, (str, int))]
        claims.append({"id": cid, "text": text, "source_ids": ids})

    numbers: dict[int, int] = {}     # source index -> [n]
    used_by: dict[int, set[str]] = {i: set() for i in range(len(kept))}
    for i, src in enumerate(kept):
        for cid in src["claim_ids"]:
            used_by[i].add(cid)

    def assign(i: int) -> int:
        if i not in numbers:
            numbers[i] = len(numbers) + 1
        return numbers[i]

    citations: list[dict] = []
    uncited: list[dict] = []
    for claim in claims[:max_claims]:
        matched: list[int] = []
        via = ""
        if claim["source_ids"]:
            for value in claim["source_ids"]:
                idx = by_id.get(value)
                if idx is not None and idx not in matched:
                    matched.append(idx)
            via = "explicit" if matched else ""
        if not matched:
            toks = _tokens(claim["text"])
            if toks:
                hits = []
                for i, src in enumerate(kept):
                    overlap = len(toks & (_tokens(src["title"]) | _tokens(src["quote"])))
                    if overlap >= min_overlap:
                        hits.append((i, overlap))
                hits.sort(key=lambda pair: (-pair[1], pair[0]))
                matched = [i for i, _ov in hits]
                via = "overlap" if matched else ""
        if matched:
            refs = []
            for i in matched[:max_refs]:
                n = assign(i)
                used_by[i].add(claim["id"])
                refs.append(n)
            citations.append({
                "claim_id": claim["id"], "claim_text": claim["text"],
                "refs": refs, "via": via,
            })
        else:
            reason = ("explicit source_ids not found" if claim["source_ids"]
                      else "no source_ids and no token overlap")
            uncited.append({"claim_id": claim["id"], "text": claim["text"], "reason": reason})

    truncated = truncated or len(claims) > max_claims

    # Number any remaining retained sources in first-appearance order, after
    # the claim-use numbers already assigned (monotonic, stable per call).
    max_assigned = max(numbers.values()) if numbers else 0
    next_n = max_assigned + 1
    for i in range(len(kept)):
        if i not in numbers:
            numbers[i] = next_n
            next_n += 1

    references: list[dict] = []
    for i, src in enumerate(kept):
        missing = [f for f in ("title", "url", "date") if not src.get(f)]
        references.append({
            "n": numbers[i], "source_id": src["id"],
            "label": src["title"] or src["id"], "url": src["url"],
            "publisher": src["publisher"], "date": src["date"],
            "used_by_claims": sorted(used_by[i]),
            "complete": not missing,
        })
    references.sort(key=lambda r: r["n"])
    references = references[:max_refs]

    incomplete: list[dict] = []
    for row in references:
        if not row["complete"]:
            missing = [f for f in ("title", "url", "date") if not row.get(f)]
            incomplete.append({
                "n": row["n"], "missing": missing,
                "reason": "cited reference missing " + ",".join(missing),
            })
    unused: list[dict] = [
        {"source_id": src["id"], "title": src["title"], "url": src["url"]}
        for i, src in enumerate(kept) if not used_by[i]
    ]
    ready = len(claims[:max_claims]) > 0 and not uncited and not incomplete

    refs_block = _render_refs(references, style, max_chars)
    refs_block, tr_refs, _n, _c = truncate_lines(refs_block, max_lines=max_refs, max_chars=4000)
    truncated = truncated or tr_refs

    draft_hint, tr1 = _handoff({
        "app": "answer_draft",
        "params": {"appendix": "References", "refs_block": refs_block, "ready": ready},
    })
    review_hint, tr2 = _handoff({
        "app": "answer_review",
        "params": {
            "check_citations": True, "uncited_claims": [u["claim_id"] for u in uncited],
            "incomplete_refs": [row["n"] for row in incomplete],
        },
    })
    prov_pairs = []
    for cit in citations:
        for ref_n in cit["refs"]:
            match = next((r for r in references if r["n"] == ref_n), None)
            if match:
                prov_pairs.append({"claim_id": cit["claim_id"], "source_id": match["source_id"]})
    provenance_hint, tr3 = _handoff({
        "app": "provenance_check", "params": {"pairs": prov_pairs},
    })
    search_hint = ""
    tr4 = False
    if uncited:
        search_hint, tr4 = _handoff({
            "app": "query_planner",
            "params": {"action": "add_query", "query": uncited[0]["text"]},
            "alt": {"app": "web_search", "params": {"query": uncited[0]["text"]}},
            "note": "find a real source for uncited claim " + uncited[0]["claim_id"],
        })

    report = _empty_state()
    report.update({
        "has_executed": True, "last_op": "build", "last_error": "",
        "last_name": name, "source_count": len(kept),
        "claim_count": len(claims[:max_claims]), "ref_count": len(references),
        "cited_claim_count": len(citations), "uncited_count": len(uncited),
        "unused_count": len(unused), "incomplete_count": len(incomplete),
        "ready": ready, "references": references[:max_refs],
        "citations": citations[:max_refs], "uncited_claims": uncited[:max_refs],
        "unused_sources": unused[:max_refs], "incomplete": incomplete[:max_refs],
        "refs_block": refs_block, "draft_hint": draft_hint,
        "review_hint": review_hint, "provenance_hint": provenance_hint,
        "search_hint": search_hint,
        "truncated": truncated or tr1 or tr2 or tr3 or tr4,
    })
    bibs = dict(state.get("bibs") or {})
    bibs[name] = _report_fields(report)
    report["bibs"] = dict(list(bibs.items())[:_MAX_BIBS])
    return _result(report, "build")


def execute_citation_builder(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    op = str(params.get("op") or "build").strip().lower()

    if op not in _OPS:
        return _failed(state, op, f"Unknown op: {op}")

    name = _cap(params.get("name") or "default", _ID_CAP) or "default"
    style = str(params.get("style", config.get("style", "numbered")) or "numbered").strip().lower()
    dedupe_by = str(params.get("dedupe_by", config.get("dedupe_by", "url")) or "url").strip().lower()
    if style not in _STYLES:
        return _failed(state, op, f"bad style: {style}")
    if dedupe_by not in _DEDUPE_KEYS:
        return _failed(state, op, f"bad dedupe_by: {dedupe_by}")

    min_overlap, ok1 = _parse_int(
        params.get("min_overlap", config.get("min_overlap", _DEFAULT_MIN_OVERLAP)),
        _DEFAULT_MIN_OVERLAP, 1, _HARD_MAX_MIN_OVERLAP,
    )
    max_sources, ok2 = _parse_int(
        params.get("max_sources", config.get("max_sources", _DEFAULT_MAX_SOURCES)),
        _DEFAULT_MAX_SOURCES, 1, _HARD_MAX_SOURCES,
    )
    max_claims, ok3 = _parse_int(
        params.get("max_claims", config.get("max_claims", _DEFAULT_MAX_CLAIMS)),
        _DEFAULT_MAX_CLAIMS, 1, _HARD_MAX_CLAIMS,
    )
    max_refs, ok4 = _parse_int(
        params.get("max_refs", config.get("max_refs", _DEFAULT_MAX_REFS)),
        _DEFAULT_MAX_REFS, 1, _HARD_MAX_REFS,
    )
    max_chars, ok5 = _parse_int(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    if not (ok1 and ok2 and ok3 and ok4 and ok5):
        return _failed(state, op, "min_overlap/max_sources/max_claims/max_refs/max_chars out of range")
    caps = {
        "min_overlap": min_overlap, "max_sources": max_sources,
        "max_claims": max_claims, "max_refs": max_refs, "max_chars": max_chars,
    }
    strip = _strip_set(params.get("strip_params", _DEFAULT_STRIP))

    if params.get("state_json") not in (None, ""):
        seeded, err = _as_obj(params.get("state_json"))
        if err:
            return _failed(state, op, f"state_json {err}")
        state = seeded

    if op == "clear":
        fresh = _empty_state()
        fresh["last_name"] = name
        if params.get("all") in (True, "true", "1", 1):
            return _result(fresh, "clear")
        bibs = dict((state.get("bibs") or {}))
        bibs.pop(name, None)
        fresh["bibs"] = bibs
        return _result(fresh, "clear")

    if op == "list":
        bibs = state.get("bibs") or {}
        report = bibs.get(name)
        if report is None:
            return _failed(state, "list", f"no bibliography named '{name}'")
        new_state = dict(state)
        new_state.update(_report_fields(report))
        new_state.update({
            "has_executed": True, "last_op": "list", "last_error": "",
            "last_name": name,
        })
        return _result(new_state, "list")

    return _execute_build(params, config, state, caps, name, style, dedupe_by, strip)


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
        if isinstance(params, dict) and isinstance(params.get("bib_state"), dict):
            return params["bib_state"]
    return {}


def generate_citation_builder_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = params.get("bib_state")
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
        f"  Sources: {state.get('source_count', 0)}  "
        f"Claims: {state.get('claim_count', 0)}  "
        f"Refs: {state.get('ref_count', 0)}  "
        f"Uncited: {state.get('uncited_count', 0)}  "
        f"Unused: {state.get('unused_count', 0)}  "
        f"Ready: {'yes' if state.get('ready') else 'no'}",
    ]
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(_res: dict):
        lines: list[str] = []
        for row in (state.get("references") or [])[:12]:
            lines.append(
                f"  [{row.get('n', '')}] {_cap(row.get('label', ''), 80)} "
                f"{_cap(row.get('url', ''), 140)}"
            )
        for key, label in (("uncited_claims", "Uncited"), ("unused_sources", "Unused"),
                           ("incomplete", "Incomplete")):
            items = state.get(key) or []
            if items:
                lines.append(f"  {label}: " + _cap(
                    ", ".join(str(i.get("claim_id") or i.get("source_id") or i.get("n", "")) for i in items[:8]),
                    260,
                ))
        hint = state.get("draft_hint") or state.get("review_hint") or state.get("search_hint")
        if hint:
            lines.append("  Next: " + _cap(hint, 360))
        elif not state.get("references"):
            lines.append("  No bibliography built yet.")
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


class CitationBuilderHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_citation_builder_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("bib_state")
        if not isinstance(state, dict):
            state = _tab_state(
                getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""),
            )
        if not state:
            state = _STATE.get(key, {})

        result = execute_citation_builder(params, config=config, state=state)
        new_state = result.pop("_state", {})
        _STATE[key] = dict(new_state)

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "bib_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"citation_builder: {result.get('op', 'build')}"
        )
