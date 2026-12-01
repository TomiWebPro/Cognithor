"""Read-only, deterministic content-level near-duplicate collapser.

Extension-only: imports are limited to AppHandler + apps._lib.*. It normalizes a
capped list of source objects, builds word bi/tri-gram shingle multisets, unions
sources at/above a Dice-similarity threshold into clusters, names a canonical
representative and emits corrected handoffs for the existing gates. State (last
analysis + recorded batches) lives in this app's own tab via _update_tabs
(tab-authoritative — issue #115; the module-local _STATE map is a fallback only).
No filesystem, network or shell I/O, no code execution and no writes to any
other tab: URLs are embedded in emitted params only, never fetched (so no
fetch_url-style destination guard applies). Stdlib json/re/collections only; no
new helper needed (reuses interface/output).
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "source_dedup"
_OPS = {"analyze", "record", "list", "clear"}

_DEFAULT_THRESHOLD = 0.85
_MIN_THRESHOLD = 0.50
_MAX_THRESHOLD = 0.99
_DEFAULT_MIN_TOKENS = 12
_HARD_MIN_TOKENS = 20
_DEFAULT_MAX_SOURCES = 40
_HARD_MAX_SOURCES = 80
_DEFAULT_MAX_CLUSTERS = 15
_HARD_MAX_CLUSTERS = 30
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_CHARS = 500

_INPUT_LIST_CAP = 200        # hard cap on a supplied JSON list before slicing
_MAX_TEXT_CHARS = 4000       # fixed bound on compared text (max_chars caps metadata only)
_MAX_BATCHES = 10            # hard cap on recorded / supplied batches
_MAX_MEMBERS = 12            # hard cap on member_ids per cluster row
_MAX_DUP_IDS = 30            # hard cap on duplicate_ids / thin_ids
_HANDOFF_CHARS = 900         # cap on each emitted params JSON
_INTERFACE_LINES = 50
_ID_CAP = 80

_TAG_RE = re.compile(r"<[^>]*>")
_WORD_RE = re.compile(r"[a-z]+")
_YEAR_RE = re.compile(r"(?<!\d)(19|20)\d{2}(?!\d)")
_TOKEN_SPLIT = re.compile(r"[^a-z0-9]+")

# Fixed stopword set (deterministic; never configurable).
_STOPWORDS = frozenset("""
a about above after again against all am an and any are as at be because been
before being below between both but by can could did do does doing down during
each few for from further had has have having he her here hers herself him
himself his how i if in into is it its itself just me more most my myself no
nor not now of off on once only or other our ours ourselves out over own same
she should so some such than that the their theirs them themselves then there
these they this those through to too under until up very was we were what when
where which while who whom why will with you your yours yourself yourselves
also may might must shall would one two three get got like via per etc
""".split())

_EMPTY_HINT = (
    'Not executed yet. Run execute with {"sources_json":[{"id":"s1",'
    '"title":"...","text":"..."},{"id":"s2","title":"...","text":"..."}]}.'
)

# Fallback only; tab state (dedup_state param / own tab) is authoritative.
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
    return _TOKEN_SPLIT.sub("_", text).strip("_")[:max_chars]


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


#201: local stand-in for gate-owned apps/_lib/params.py::coerce_float (NaN/±inf guard + clamp).
def _parse_threshold(value):
    if value is None or value == "":
        return _DEFAULT_THRESHOLD, True
    try:
        t = float(value)
    except (TypeError, ValueError):
        return _DEFAULT_THRESHOLD, False
    if t != t or t < _MIN_THRESHOLD or t > _MAX_THRESHOLD:  # NaN guard
        return _DEFAULT_THRESHOLD, False
    return t, True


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


def _sanitize_source(item: dict, index: int, max_chars: int):
    """Return (sanitized_source, truncated) with bounded string fields."""
    out: dict = {}
    tr = False
    sid, id_tr = _cap_ex(item.get("id") or "", _ID_CAP)
    for key in ("url", "title", "snippet", "date", "type"):
        val, t = _cap_ex(item.get(key) or "", max_chars)
        out[key] = val
        tr = tr or t
    # Comparison text is bounded by a fixed cap, NOT max_chars: truncating prose
    # to the metadata cap would make long distinct sources look identical.
    text, text_tr = _cap_ex(item.get("text") or "", _MAX_TEXT_CHARS)
    out["text"] = text
    out["id"] = sid or f"s{index + 1}"
    return out, bool(tr) or id_tr or text_tr


def _meta_rep(source: dict) -> dict:
    """Metadata-only source shape for compact downstream handoffs (no bulk text)."""
    return {
        "id": source.get("id", ""), "url": source.get("url", ""),
        "title": source.get("title", ""), "snippet": source.get("snippet", ""),
        "date": source.get("date", ""), "type": source.get("type", ""),
    }


# #233: local stand-in for gate-owned apps/_lib/text.py::word_tokens
def _tokens(source: dict) -> list[str]:
    text = " ".join(str(source.get(k) or "") for k in ("title", "snippet", "text"))
    text = _TAG_RE.sub(" ", text)
    text = unicodedata.normalize("NFKC", text).casefold()
    return [
        tok for tok in _WORD_RE.findall(text)
        if len(tok) > 1 and tok not in _STOPWORDS
    ]


# --- Issue #193: local stand-in for gate-owned apps._lib/similarity.py -------
# Apps may not import each other and gate solely owns apps/_lib/, so this block
# is replicated byte-for-byte in code_scan / diagnose / source_dedup until the
# helper lands (request filed in proposals/_lib-requests.md). Change all three
# together — do not let the scoring policies drift again.
def text_shingles(tokens, n=(2, 3)) -> Counter:
    """Multiset of contiguous token n-grams (2/3-grams by default)."""
    toks = list(tokens)
    out: Counter = Counter()
    for k in n:
        for i in range(len(toks) - k + 1):
            out[tuple(toks[i:i + k])] += 1
    return out
def dice_shared(a: Counter, b: Counter) -> tuple:
    """(score, shared_count); min/max denominator, clamped to [0, 1]."""
    keys = a.keys() | b.keys()
    numer = sum(min(a.get(k, 0), b.get(k, 0)) for k in keys)
    denom = sum(max(a.get(k, 0), b.get(k, 0)) for k in keys)
    return (max(0.0, min(1.0, numer / denom)) if denom else 0.0), numer
def dice(a: Counter, b: Counter) -> float:
    """Clamped multiset Dice with the single #193 policy: both-empty -> 0.0."""
    return dice_shared(a, b)[0]
def jaccard(a, b) -> float:
    """Set Jaccard with the same both-empty -> 0.0 policy."""
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _year_of(source: dict) -> str:
    match = _YEAR_RE.search(str(source.get("date") or ""))
    return match.group(0) if match else ""


#206: local stand-in for gate-owned apps/_lib/output.py::capped_json (JSON dump + char cap + truncation flag).
def _handoff(obj: dict):
    out, tr, _ = truncate_text(json.dumps(obj, ensure_ascii=False), max_chars=_HANDOFF_CHARS, marker="")
    return out, bool(tr)


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "batches": [], "raw_count": 0, "distinct_count": 0, "collapsed": 0,
        "clean": True, "clusters": [], "canonical_sources": [],
        "duplicate_ids": [], "thin_ids": [], "truncated": False,
        "saturation_batches": [], "diversity": [], "focus": None, "search": None,
    }


def _result(state: dict, op: str, error: str = "") -> dict:
    summary = (
        f"source_dedup: {op} -> sources={state.get('raw_count', 0)} "
        f"distinct={state.get('distinct_count', 0)} "
        f"clean={'yes' if state.get('clean') else 'no'}"
    )
    if error:
        summary = f"source_dedup failed: {error}"
    return {
        "success": not error, "op": op, "error": error or None,
        "raw_count": state.get("raw_count", 0),
        "distinct_count": state.get("distinct_count", 0),
        "collapsed": state.get("collapsed", 0),
        "clusters": state.get("clusters", []),
        "canonical_sources": state.get("canonical_sources", []),
        "duplicate_ids": state.get("duplicate_ids", []),
        "thin_ids": state.get("thin_ids", []),
        "clean": bool(state.get("clean", True)),
        "saturation_batch_json": state.get("saturation_batch_json", "[]"),
        "diversity_json": state.get("diversity_json", "[]"),
        "focus_hint": state.get("focus_hint", ""),
        "search_hint": state.get("search_hint", ""),
        "truncated": bool(state.get("truncated")),
        "past_action_summary": summary, "_state": state,
    }


def _failed(state: dict, op: str, err: str) -> dict:
    state = dict(state)
    state.update({"has_executed": True, "last_op": op, "last_error": err})
    return _result(state, op, err)


def _analyze_batch(sources: list[dict], query: str, caps: dict):
    """Dedupe one batch. Returns (analysis, truncated)."""
    threshold = caps["threshold"]
    min_tokens = caps["min_tokens"]
    max_clusters = caps["max_clusters"]
    max_chars = caps["max_chars"]

    sh: list[Counter] = []
    years: list[str] = []
    clusterable: list[int] = []
    for i, src in enumerate(sources):
        toks = _tokens(src)
        sh.append(text_shingles(toks) if len(toks) >= min_tokens else Counter())
        years.append(_year_of(src))
        if len(toks) >= min_tokens:
            clusterable.append(i)

    parent = list(range(len(sources)))
    min_edge = [1.0] * len(sources)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(i, j, score):
        ri, rj = find(i), find(j)
        if ri == rj:
            min_edge[ri] = min(min_edge[ri], score)
            return
        if ri > rj:
            ri, rj = rj, ri
        parent[rj] = ri
        min_edge[ri] = min(min_edge[ri], min_edge[rj], score)

    for pos, i in enumerate(clusterable):
        for j in clusterable[pos + 1:]:
            yi, yj = years[i], years[j]
            if yi and yj and yi != yj:
                continue  # conservative guard: distinct stated years stay distinct
            score = dice(sh[i], sh[j])
            if score >= threshold:
                union(i, j, score)

    groups: dict[int, list[int]] = {}
    for i in clusterable:
        groups.setdefault(find(i), []).append(i)

    canonical_idx: list[int] = []
    dup_ids: list[str] = []
    clusters: list[dict] = []
    truncated = False
    for root in sorted(groups):
        members = groups[root]
        canonical_idx.append(members[0])
        if len(members) < 2:
            continue
        ids = [str(sources[i]["id"]) for i in members]
        if len(ids) - 1 > _MAX_MEMBERS:
            extra = len(ids) - 1 - _MAX_MEMBERS
            ids = ids[:_MAX_MEMBERS + 1]
            truncated = True
        else:
            extra = 0
        canonical_sources = [sources[i] for i in members]
        titles, ttr = _cap_ex(
            ", ".join(str(s.get("title") or s.get("id") or "") for s in canonical_sources),
            max_chars,
        )
        truncated = truncated or ttr
        score = min(min_edge[find(root)], 1.0)
        reason = f"shingle Dice {score:.2f} >= {threshold:.2f}"
        reason, rtr = _cap_ex(reason + (f" (+{extra} more)" if extra else ""), max_chars)
        truncated = truncated or rtr
        clusters.append({
            "canonical": ids[0], "member_ids": ids[1:], "titles": titles,
            "similarity": round(score, 4), "reason": reason,
        })
        for mid in ids[1:]:
            if len(dup_ids) < _MAX_DUP_IDS:
                dup_ids.append(mid)
            else:
                truncated = True

    thin: list[str] = []
    for i, src in enumerate(sources):
        if i in clusterable:
            continue
        thin.append(str(src["id"]))
        canonical_idx.append(i)

    canonical_idx = sorted(set(canonical_idx))
    canonical_sources = [sources[i] for i in canonical_idx]
    distinct_count = len(canonical_idx)
    raw_count = len(sources)

    if len(clusters) > max_clusters:
        clusters = sorted(
            clusters, key=lambda c: (-len(c["member_ids"]), c["canonical"]),
        )[:max_clusters]
        truncated = True
    clusters = sorted(clusters, key=lambda c: (-len(c["member_ids"]), c["canonical"]))

    canonical_ids = [str(s["id"]) for s in canonical_sources]
    batch_params = {"query": str(query or "deduped sources"),
                    "sources": canonical_ids, "claims": []}

    focus = None
    if clusters:
        top = clusters[0]
        canon = top["canonical"]
        mirror = top["member_ids"][0] if top["member_ids"] else ""
        focus = {
            "app": "source_rank",
            "params": {
                "sources": [
                    _meta_rep(s) for s in canonical_sources
                    if str(s["id"]) in (canon, mirror)
                ],
            },
            "alt": {
                "app": "provenance_check",
                "params": {"sources_json": json.dumps(
                    [{"id": canon}, {"id": mirror, "origin": canon}],
                    ensure_ascii=False,
                )},
            },
        }

    search = None
    if clusters:
        topic = canonical_sources[0].get("title") or canonical_sources[0]["id"]
        topic = _cap(topic, max_chars)
        q = f"{topic} - duplicated - syndicated - republished - mirrored"
        search = {
            "app": "research_loop", "mode": "plan",
            "params": {"goal": _cap(query or topic, max_chars), "query": q},
            "alt": {"app": "web_search", "params": {"query": q}},
        }

    analysis = {
        "raw_count": raw_count, "distinct_count": distinct_count,
        "collapsed": raw_count - distinct_count, "clean": not bool(clusters),
        "clusters": clusters, "canonical_sources": canonical_sources,
        "duplicate_ids": dup_ids[:_MAX_DUP_IDS], "thin_ids": thin[:_MAX_DUP_IDS],
        "saturation_batch": batch_params, "focus": focus, "search": search,
    }
    return analysis, truncated


def _analyze(params: dict, config: dict, state: dict, caps: dict, use_store: bool) -> dict:
    sources_raw, err = _as_list(params.get("sources_json") or [])
    if err:
        return _failed(state, "analyze", f"sources_json {err}")
    batches_raw, err = _as_list(params.get("batches_json") or [])
    if err:
        return _failed(state, "analyze", f"batches_json {err}")

    max_sources = caps["max_sources"]
    max_chars = caps["max_chars"]
    truncated = len(sources_raw) > _INPUT_LIST_CAP or len(batches_raw) > _MAX_BATCHES
    if truncated:
        sources_raw = sources_raw[:_INPUT_LIST_CAP]
        batches_raw = batches_raw[:_MAX_BATCHES]

    batches: list[dict] = []
    if batches_raw:
        for batch in batches_raw:
            if not isinstance(batch, dict):
                return _failed(state, "analyze", "each batch must be an object")
            srcs, err = _as_list(batch.get("sources") or [])
            if err:
                return _failed(state, "analyze", f"batch sources {err}")
            batches.append({"query": str(batch.get("query") or ""), "sources": srcs})
    else:
        batches.append({"query": str(params.get("query") or ""), "sources": sources_raw})

    if use_store:
        stored = state.get("batches") or []
        if isinstance(stored, list):
            batches = stored + batches
        if len(batches) > _MAX_BATCHES:
            batches = batches[-_MAX_BATCHES:]
            truncated = True

    all_sources: list[dict] = []
    analyses: list[dict] = []
    for batch in batches:
        srcs_raw = batch.get("sources") or []
        if len(srcs_raw) > max_sources:
            srcs_raw = srcs_raw[:max_sources]
            truncated = True
        clean_srcs: list[dict] = []
        for idx, item in enumerate(srcs_raw):
            if not isinstance(item, dict):
                return _failed(state, "analyze", "each source must be an object")
            s, t = _sanitize_source(item, idx, max_chars)
            clean_srcs.append(s)
            truncated = truncated or t
        batch["sources"] = clean_srcs
        analysis, tr = _analyze_batch(clean_srcs, batch.get("query", ""), caps)
        analyses.append(analysis)
        all_sources.extend(analysis["canonical_sources"])
        truncated = truncated or tr

    raw_count = sum(a["raw_count"] for a in analyses)
    distinct_count = sum(a["distinct_count"] for a in analyses)
    clusters: list[dict] = []
    for a in analyses:
        clusters.extend(a["clusters"])
    if len(clusters) > caps["max_clusters"]:
        clusters = clusters[:caps["max_clusters"]]
        truncated = True
    dup_ids: list[str] = []
    thin_ids: list[str] = []
    for a in analyses:
        for d in a["duplicate_ids"]:
            if len(dup_ids) < _MAX_DUP_IDS:
                dup_ids.append(d)
            else:
                truncated = True
        for t in a["thin_ids"]:
            if len(thin_ids) < _MAX_DUP_IDS:
                thin_ids.append(t)
            else:
                truncated = True

    # Canonical reps across batches, deduped by id, bounded.
    seen: set[str] = set()
    canonical_sources: list[dict] = []
    for s in all_sources:
        sid = str(s["id"])
        if sid in seen:
            continue
        seen.add(sid)
        if len(canonical_sources) >= max_sources:
            truncated = True
            break
        canonical_sources.append(_meta_rep(s))

    sat_batches = [a["saturation_batch"] for a in analyses]
    if len(sat_batches) > _MAX_BATCHES:
        sat_batches = sat_batches[:_MAX_BATCHES]
        truncated = True
    sat_json, strn = _handoff(sat_batches)
    diversity_json, dtr = _handoff(canonical_sources)
    focus = next((a["focus"] for a in analyses if a["focus"]), None)
    search = next((a["search"] for a in analyses if a["search"]), None)
    focus_hint, ftr = _handoff(focus) if focus else ("", False)
    search_hint, shtr = _handoff(search) if search else ("", False)
    truncated = truncated or strn or dtr or ftr or shtr

    new_state = dict(state)
    new_state.update({
        "has_executed": True, "last_op": "record" if use_store else "analyze",
        "last_error": "", "batches": batches if use_store else state.get("batches", []),
        "raw_count": raw_count, "distinct_count": distinct_count,
        "collapsed": raw_count - distinct_count, "clean": not bool(clusters),
        "clusters": clusters, "canonical_sources": canonical_sources,
        "duplicate_ids": dup_ids, "thin_ids": thin_ids,
        "saturation_batches": sat_batches, "diversity": canonical_sources,
        "focus": focus, "search": search,
        "saturation_batch_json": sat_json, "diversity_json": diversity_json,
        "focus_hint": focus_hint, "search_hint": search_hint,
        "truncated": bool(state.get("truncated")) or truncated,
    })
    return _result(new_state, "record" if use_store else "analyze")


def execute_source_dedup(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    op = str(params.get("op") or "analyze").strip().lower()

    if op not in _OPS:
        return _failed(state, op, f"Unknown op: {op}")
    if op == "clear":
        return _result(_empty_state(), "clear")

    threshold, ok1 = _parse_threshold(
        params.get("threshold", config.get("threshold", str(_DEFAULT_THRESHOLD)))
    )
    min_tokens, ok2 = _parse_cap(
        params.get("min_tokens", config.get("min_tokens", _DEFAULT_MIN_TOKENS)),
        _DEFAULT_MIN_TOKENS, 1, _HARD_MIN_TOKENS,
    )
    max_sources, ok3 = _parse_cap(
        params.get("max_sources", config.get("max_sources", _DEFAULT_MAX_SOURCES)),
        _DEFAULT_MAX_SOURCES, 1, _HARD_MAX_SOURCES,
    )
    max_clusters, ok4 = _parse_cap(
        params.get("max_clusters", config.get("max_clusters", _DEFAULT_MAX_CLUSTERS)),
        _DEFAULT_MAX_CLUSTERS, 1, _HARD_MAX_CLUSTERS,
    )
    max_chars, ok5 = _parse_cap(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    if not (ok1 and ok2 and ok3 and ok4 and ok5):
        return _failed(
            state, op,
            "threshold/min_tokens/max_sources/max_clusters/max_chars out of range",
        )
    caps = {
        "threshold": threshold, "min_tokens": min_tokens,
        "max_sources": max_sources, "max_clusters": max_clusters,
        "max_chars": max_chars,
    }

    if op == "list":
        new_state = dict(state)
        new_state.update({"has_executed": True, "last_op": "list", "last_error": ""})
        result = _result(new_state, "list")
        batches = state.get("batches") or []
        result["batches"] = [
            {"query": b.get("query", ""), "source_count": len(b.get("sources") or [])}
            for b in batches if isinstance(b, dict)
        ]
        return result

    if op == "record":
        raw = params.get("batch")
        if raw in (None, ""):
            return _failed(state, op, "batch is required for op=record")
        data = raw
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except (ValueError, TypeError):
                return _failed(state, op, "batch must be a valid JSON object")
        if not isinstance(data, dict):
            return _failed(state, op, "batch must be a JSON object")
        srcs, err = _as_list(data.get("sources") or [])
        if err:
            return _failed(state, op, f"batch sources {err}")
        if not srcs:
            return _failed(state, op, "batch sources must not be empty")
        batch = {"query": str(data.get("query") or ""), "sources": srcs}
        return _analyze(
            {"sources_json": [], "batches_json": [batch]},
            config, state, caps, use_store=True,
        )

    return _analyze(params, config, state, caps, use_store=False)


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
    # Issue #196: read own tab state via the sanctioned context accessor
    # (AppHandlerContext.list_open_tabs) instead of private _svc raw SQL.
    try:
        rows = ctx.list_open_tabs(agent_id, max_tabs=40) or []
    except Exception:
        rows = []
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
        if isinstance(params, dict) and isinstance(params.get("dedup_state"), dict):
            return params["dedup_state"]
    return {}


def generate_dedup_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = _load_state(params.get("dedup_state"))
    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    result = None
    if has_executed:
        result = {"success": not last_error, "error": last_error}

    clusters = state.get("clusters") if isinstance(state.get("clusters"), list) else []
    counts_line = (
        f"  Sources: {state.get('raw_count', 0)}  "
        f"Distinct: {state.get('distinct_count', 0)}  "
        f"Collapsed: {state.get('collapsed', 0)}  "
        f"Clean: {'yes' if state.get('clean', True) else 'no'}"
    )
    request_lines = [counts_line]
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(_res: dict):
        lines: list[str] = []
        for row in clusters[:12]:
            if not isinstance(row, dict):
                continue
            lines.append(
                f"  {row.get('canonical', '')} <- "
                f"{','.join(row.get('member_ids') or [])} "
                f"({row.get('similarity', 0)}) — {row.get('reason', '')}"
            )
        dups = state.get("duplicate_ids") or []
        if dups:
            lines.append("  Drop: " + _cap(", ".join(dups[:12]), 200))
        thin = state.get("thin_ids") or []
        if thin:
            lines.append("  Thin: " + _cap(", ".join(thin[:12]), 200))
        focus = state.get("focus_hint") or state.get("search_hint") or ""
        if focus:
            lines.append("  Next: " + _cap(focus, 360))
        elif not clusters:
            lines.append("  No near-duplicates found (clean).")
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


class SourceDedupHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_dedup_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = _load_state(params.get("dedup_state"))
        if not state:
            state = _tab_state(
                getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""),
            )
        if not state:
            state = _STATE.get(key, {})

        result = execute_source_dedup(params, config=config, state=state)
        new_state = result.pop("_state", {})
        _STATE[key] = dict(new_state)

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "dedup_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"source_dedup: {result.get('op', 'analyze')}"
        )
