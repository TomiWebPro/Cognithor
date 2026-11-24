"""search_pool — per-agent, tab-state web_search result-set aggregator.

Pools several web_search result sets, canonicalizes/dedupes URLs across
queries, tracks per-query yield, and emits a capped unified sources list plus
a ready-to-paste source_rank params sketch. Deterministic, offline, stdlib
only; no network/filesystem/shell I/O. The tab is the single source of truth
(issue #115): canonical state is carried in an explicit `pool_state` param and
echoed to this app's own tab via _update_tabs. A module-local dict keyed by
agent_id is a fallback only, never an authoritative cross-agent ledger.
"""
from __future__ import annotations

import json
import urllib.parse
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "search_pool"

_DEFAULT_MAX_SOURCES = 30
_HARD_MAX_SOURCES = 60
_DEFAULT_MAX_SETS = 12
_HARD_MAX_SETS = 30
_DEFAULT_MAX_URL_CHARS = 300
_HARD_MAX_URL_CHARS = 1000
_DEFAULT_MAX_CHARS = 120
_HARD_MAX_CHARS = 500
_DATE_CHARS = 20
_INPUT_ROW_CAP = 300          # hard cap on normalized rows held in state
_SOURCE_LINES = 24
_PER_QUERY_CAP = 30
_INTERFACE_LINES = 50
_RANK_PREVIEW_CHARS = 700

# Tracking query params dropped before URL normalization/dedupe.
_TRACKING_PARAMS = {
    "ref", "ref_src", "fbclid", "gclid", "gbraid", "wbraid", "mc_cid",
    "mc_eid", "igshid", "mkt_tok", "vero_id", "oly_enc_id", "spm", "scm",
}

# Fallback only; tab state (pool_state param) is authoritative.
_POOLS: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _as_bool(value, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "no", "off")
    return default if value is None else bool(value)


def _cap_ex(value, max_chars: int):
    """Return (capped single-line text, was_truncated).

    Local stand-in until gate lands apps._lib.output.cap_field_ex (issue #142).
    """
    if value is None:
        return "", False
    text = " ".join(str(value).split())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, tr


def _cap(value, limit: int) -> str:
    """Whitespace-collapse then cap via the shared output helper (no I/O)."""
    return _cap_ex(value, limit)[0]


def _canonical_url(value) -> str:
    """Lowercase scheme/host, drop fragment + utm_*/tracking params + trailing slash.

    Byte-identical to source_rank._normalize_url; local stand-in until gate
    lands apps._lib.url.canonical_url (issue #151). Keep this body unchanged.
    """
    try:
        parts = urllib.parse.urlsplit(str(value or "").strip())
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https"):
            return ""
        host = (parts.hostname or "").lower().rstrip(".")
        if not host:
            return ""
        try:
            port = parts.port
        except ValueError:
            return ""
        path = (parts.path or "").rstrip("/")
        query_pairs = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
            if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
        ]
        query = urllib.parse.urlencode(query_pairs)
        netloc = host
        if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
            netloc = f"{host}:{port}"
        norm = f"{scheme}://{netloc}{path}"
        return f"{norm}?{query}" if query else norm
    except (ValueError, TypeError):
        return ""


def _normalize_row(item: dict, query: str, canonical: str, max_url_chars: int, max_chars: int):
    """Return (row, char_capped) for one valid result row."""
    title, t_cap = _cap_ex(item.get("title"), max_url_chars)
    snippet, s_cap = _cap_ex(item.get("snippet"), max_url_chars)
    date, d_cap = _cap_ex(item.get("date"), _DATE_CHARS)
    label, q_cap = _cap_ex(query, max_chars)
    row = {"url": canonical, "query": label or "(no query)"}
    if title:
        row["title"] = title
    if snippet:
        row["snippet"] = snippet
    if date:
        row["date"] = date
    return row, (t_cap or s_cap or d_cap or q_cap)


def _parse_sets(raw, max_sets: int):
    """Return (sets, error). sets is a list of {query, results:[dict,...]}."""
    if raw is None:
        raw = "[]"
    if isinstance(raw, (list, dict)):
        data = raw
    elif isinstance(raw, str):
        if not raw.strip():
            data = []
        else:
            try:
                data = json.loads(raw)
            except Exception:
                return None, "sets_json is not valid JSON"
    else:
        return None, "sets_json must be a JSON list of result sets"
    if not isinstance(data, list):
        return None, "sets_json must be a JSON list of result sets"
    return data[:max_sets], None


def _dedupe(rows: list[dict], prefer_first: bool, max_sources: int):
    """Collapse rows by canonical URL; return (sources, per_query, duplicates, truncated)."""
    by_url: dict[str, int] = {}
    winners: list[dict] = []
    duplicates = 0
    for row in rows:
        url = row["url"]
        if url in by_url:
            duplicates += 1
            idx = by_url[url]
            if not prefer_first and len(row.get("snippet", "")) > len(winners[idx].get("snippet", "")):
                winners[idx] = dict(row)
        else:
            by_url[url] = len(winners)
            winners.append(dict(row))

    raw_by_query: dict[str, int] = {}
    for row in rows:
        q = row.get("query") or "(no query)"
        raw_by_query[q] = raw_by_query.get(q, 0) + 1
    kept_by_query: dict[str, int] = {}
    for row in winners:
        q = row.get("query") or "(no query)"
        kept_by_query[q] = kept_by_query.get(q, 0) + 1

    query_order: list[str] = []
    for row in rows:
        q = row.get("query") or "(no query)"
        if q not in query_order:
            query_order.append(q)
    per_query_all = [
        {"query": q, "raw": raw_by_query.get(q, 0), "kept": kept_by_query.get(q, 0)}
        for q in query_order
    ]
    per_query_truncated = len(per_query_all) > _PER_QUERY_CAP
    per_query = per_query_all[:_PER_QUERY_CAP]

    sources_truncated = len(winners) > max_sources
    sources = winners[:max_sources]
    return sources, per_query, duplicates, (sources_truncated or per_query_truncated)


def _source_rank_params(sources: list[dict]) -> dict:
    rows = []
    for s in sources:
        row = {"url": s["url"]}
        if s.get("title"):
            row["title"] = s["title"]
        if s.get("snippet"):
            row["snippet"] = s["snippet"]
        if s.get("date"):
            row["date"] = s["date"]
        rows.append(row)
    return {"sources": rows}


def _error(message: str, op: str = "pool") -> dict:
    return {
        "success": False,
        "op": op,
        "sources": [],
        "source_count": 0,
        "raw_count": 0,
        "duplicates": 0,
        "per_query": [],
        "source_rank_params": {},
        "truncated": False,
        "error": message,
        "past_action_summary": f"search_pool: error: {message}",
    }


def _tab_rows_from_web_search(ctx, agent_id: str, labels, max_url_chars: int, max_chars: int):
    """Optional allowlisted live-tab read of web_search results (offline fallback).

    Returns (rows, note). Never raises: a missing tab or helper simply yields
    no rows plus a short note in the interface.
    """
    if not agent_id or not isinstance(labels, (list, tuple)) or not labels:
        return [], ""
    wanted = {str(x) for x in labels if str(x).strip()}
    if not wanted:
        return [], ""
    records = None
    try:
        finder = getattr(ctx, "list_open_tabs", None)
        if callable(finder):
            records = finder(agent_id)
    except Exception:
        records = None
    if records is None:
        try:
            mgr = getattr(ctx, "_agent_app_mgr", None)
            finder = getattr(mgr, "list_open_apps", None)
            if callable(finder):
                records = finder(agent_id)
        except Exception:
            records = None
    if records is None:
        try:
            mgr = getattr(ctx, "_agent_app_mgr", None)
            query = getattr(getattr(mgr, "_svc", None), "query", None)
            if callable(query):
                records = query(
                    "SELECT app_id, tab_label, params FROM agent_open_apps "
                    "WHERE agent_id = ? ORDER BY opened_at LIMIT ?",
                    (agent_id, 40),
                )
        except Exception:
            records = None

    rows: list[dict] = []
    missing: list[str] = []
    seen = set(wanted)
    for rec in (records or []):
        try:
            app_id = str(rec.get("app_id") or "")
            label = str(rec.get("tab_label") or "")
            raw = rec.get("params")
            params = json.loads(raw) if isinstance(raw, str) and raw else (raw if isinstance(raw, dict) else {})
        except Exception:
            continue
        if app_id != "web_search" or label not in wanted:
            continue
        seen.discard(label)
        result = params.get("result") if isinstance(params, dict) else None
        if not isinstance(result, dict):
            continue
        query = _cap(result.get("query") or label, max_chars)
        for item in (result.get("results") or []):
            if not isinstance(item, dict):
                continue
            canonical = _canonical_url(item.get("url"))
            if not canonical:
                continue
            row, _capped = _normalize_row(item, query, canonical, max_url_chars, max_chars)
            rows.append(row)
    missing = sorted(seen)
    note = f"tab read skipped: {', '.join(missing)}" if missing else ""
    return rows, note


def execute_search_pool(params: dict, config: Optional[dict] = None, state: Optional[dict] = None,
                        ctx=None) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    op = str(params.get("op") or "pool").strip().lower()
    if op not in ("pool", "add", "list", "clear"):
        return _error(f"unknown op: {op}")

    if op == "clear":
        new_state = {"rows": [], "has_executed": True, "last_op": "clear",
                     "last_error": "", "last_summary": "", "tab_note": ""}
        result = {
            "success": True, "op": op, "sources": [], "source_count": 0,
            "raw_count": 0, "duplicates": 0, "per_query": [],
            "source_rank_params": {}, "truncated": False,
            "past_action_summary": "search_pool: cleared",
        }
        result["_state"] = new_state
        return result

    max_sources = _clamp_int(
        params.get("max_sources", config.get("max_sources", _DEFAULT_MAX_SOURCES)),
        _DEFAULT_MAX_SOURCES, 1, _HARD_MAX_SOURCES,
    )
    max_sets = _clamp_int(
        params.get("max_sets", config.get("max_sets", _DEFAULT_MAX_SETS)),
        _DEFAULT_MAX_SETS, 1, _HARD_MAX_SETS,
    )
    max_url_chars = _clamp_int(
        config.get("max_url_chars", _DEFAULT_MAX_URL_CHARS),
        _DEFAULT_MAX_URL_CHARS, 1, _HARD_MAX_URL_CHARS,
    )
    max_chars = _clamp_int(
        params.get("max_chars", _DEFAULT_MAX_CHARS),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    prefer_first = _as_bool(params.get("prefer_first", True), True)

    base_rows = list(state.get("rows", [])) if op in ("add", "list") else []
    sets: list = []
    live_rows: list[dict] = []
    truncated = False
    tab_note = ""

    if op in ("pool", "add"):
        parsed, err = _parse_sets(params.get("sets_json", "[]"), max_sets)
        if err:
            return _error(err, op)
        sets = list(parsed or [])
        if len(parsed or []) > max_sets:
            truncated = True

        live_rows, tab_note = _tab_rows_from_web_search(
            ctx, str(params.get("agent_id") or ""), params.get("tabs"), max_url_chars, max_chars
        )

    # Normalize all input rows (explicit sets + existing state on add/list + optional tabs).
    rows: list[dict] = []
    for row in base_rows:
        if isinstance(row, dict) and row.get("url"):
            rows.append(dict(row))
    for item_set in sets:
        if not isinstance(item_set, dict):
            continue
        query = _cap(item_set.get("query") or "", max_chars)
        results = item_set.get("results")
        if not isinstance(results, list):
            continue
        for item in results:
            if not isinstance(item, dict):
                continue
            canonical = _canonical_url(item.get("url"))
            if not canonical:
                continue
            row, capped = _normalize_row(item, query, canonical, max_url_chars, max_chars)
            rows.append(row)
            truncated = truncated or capped
    rows.extend(live_rows)

    if len(rows) > _INPUT_ROW_CAP:
        rows = rows[:_INPUT_ROW_CAP]
        truncated = True

    sources, per_query, duplicates, dedupe_truncated = _dedupe(rows, prefer_first, max_sources)
    truncated = truncated or dedupe_truncated

    if not rows:
        if op == "list":
            return _error("no pooled sources yet (run pool or add first)", op)
        return _error("no valid results (each result needs an http(s) url)", op)

    summary = (
        f"search_pool: sources={len(sources)} raw={len(rows)} "
        f"duplicates={duplicates} sets={len(per_query)}"
    )
    result = {
        "success": True,
        "op": op,
        "sources": sources,
        "source_count": len(sources),
        "raw_count": len(rows),
        "duplicates": duplicates,
        "per_query": per_query,
        "source_rank_params": _source_rank_params(sources),
        "truncated": truncated,
        "past_action_summary": summary,
    }
    if tab_note:
        result["error"] = tab_note
    result["_state"] = {
        "rows": rows,
        "has_executed": True,
        "last_op": op,
        "last_error": tab_note,
        "last_summary": summary,
        "tab_note": tab_note,
    }
    return result


def generate_search_pool_interface(params: dict, tab_label: Optional[str] = None) -> str:
    sources = params.get("sources") if isinstance(params.get("sources"), list) else []
    per_query = params.get("per_query") if isinstance(params.get("per_query"), list) else []
    raw_count = _clamp_int(params.get("raw_count", 0), 0, 0, 10 ** 9)
    duplicates = _clamp_int(params.get("duplicates", 0), 0, 0, 10 ** 9)
    truncated = bool(params.get("truncated"))
    last_error = params.get("last_error") or ""
    has_executed = bool(params.get("has_executed")) or bool(sources)

    if has_executed or last_error:
        result = {
            "success": not last_error or bool(sources),
            "sources": sources,
            "per_query": per_query,
            "source_rank_params": params.get("source_rank_params") or {},
            "error": last_error,
        }
        request_lines = [f"  Sources: {len(sources)}  Raw: {raw_count}  "
                         f"Duplicates: {duplicates}  Sets: {len(per_query)}"]
        if truncated:
            request_lines.append("  ... (truncated)")
    else:
        result = None
        request_lines = ["  Sources: 0  Raw: 0  Duplicates: 0  Sets: 0"]

    def success_lines(res: dict):
        lines: list[str] = []
        for i, src in enumerate(res.get("sources", [])[:_SOURCE_LINES], 1):
            q = src.get("query") or "(no query)"
            lines.append(f"  {i}. {src.get('url', '')} <- {q}")
        params_sketch = res.get("source_rank_params") or {}
        sketch, _t, _c = truncate_text(
            json.dumps(params_sketch, ensure_ascii=False),
            max_chars=_RANK_PREVIEW_CHARS,
        )
        lines.append(f"  Rank: {sketch}")
        return lines

    rendered = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run {"op": "pool", "sets_json": '
        '"[{\\"query\\": \\"...\\", \\"results\\": [{\\"url\\": \\"https://...\\", '
        '\\"title\\": \\"...\\"}]}]"}.',
    )
    out, _tr, _lines, _chars = truncate_lines(rendered, max_lines=_INTERFACE_LINES)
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


def _tab_pool_state(ctx, agent_id: str, tab_label: str) -> dict:
    """Read this app's own tab back through the injected context (read-only)."""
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
        if isinstance(params, dict) and isinstance(params.get("pool_state"), dict):
            return params["pool_state"]
    return {}


class SearchPoolHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_search_pool_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("pool_state")
        if not isinstance(state, dict) or not state:
            state = _tab_pool_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
        if not state:
            state = _POOLS.get(key, {})

        result = execute_search_pool(params, config=config, state=state, ctx=getattr(self, "ctx", None))
        new_state = result.pop("_state", {})

        # Only adopt new state on success/clear; errors leave the authoritative
        # ledger untouched (clean failure semantics).
        if result.get("success") or result.get("op") == "clear":
            _POOLS[key] = new_state
        else:
            new_state["rows"] = state.get("rows", [])

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "sources": result.get("sources", []),
                    "per_query": result.get("per_query", []),
                    "raw_count": result.get("raw_count", 0),
                    "duplicates": result.get("duplicates", 0),
                    "source_rank_params": result.get("source_rank_params", {}),
                    "truncated": result.get("truncated", False),
                    "has_executed": new_state.get("has_executed", False),
                    "last_error": new_state.get("last_error", ""),
                    "pool_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"search_pool: sources={result.get('source_count', 0)} "
            f"raw={result.get('raw_count', 0)} duplicates={result.get('duplicates', 0)} "
            f"sets={len(result.get('per_query', []))}"
        )
