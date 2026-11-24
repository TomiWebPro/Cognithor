"""Offline, deterministic evidence-base diversity audit held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. The last
audit pass (capped sources + dimensions + flags + gaps + planner sketch) is
echoed to this app's own tab via _update_tabs under the same _tab_label so it
survives the per-turn context rebuild (the grounding_check/field_extract
tab-authoritative pattern — issue #115; the module-local _STATE map is a
fallback only). No filesystem, network or shell I/O and no code execution:
URLs are parsed with urllib.parse, never fetched.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from typing import Optional
from urllib.parse import urlparse

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "source_diversity"
_OPS = {"audit", "clear"}
_DIMENSIONS = ("domain", "outlet", "year", "type", "country")

_DEFAULT_MAX_SOURCES = 40
_HARD_MAX_SOURCES = 100
_DEFAULT_MAX_FIELD = 80
_HARD_MAX_FIELD = 200
_DEFAULT_MAX_GAPS = 8
_HARD_MAX_GAPS = 20
_DEFAULT_MAX_CHARS = 300
_HARD_MAX_CHARS = 1000
_DEFAULT_THRESHOLD = 0.5

_INPUT_SOURCE_CAP = 200     # hard cap on JSON list length before slicing
_ID_CAP = 120
_YEAR_RE = re.compile(r"(?<!\d)(19|20)\d{2}(?!\d)")

_FLAG_CAP = 20              # hard cap on retained flags (5 dimensions + low-variety)
_DIM_LINES = 10             # dimension rows shown in the interface
_FLAG_LINES = 8             # flag rows shown in the interface
_GAP_LINES = 6              # gap rows shown in the interface
_INTERFACE_LINES = 50

# Dimension-specific gap-filling phrases and planner hints.
_FILL = {
    "domain": "(site:.edu OR site:.gov OR site:.org)",
    "outlet": "from multiple independent outlets",
    "year": "recent and older years",
    "type": "filetype:pdf OR official report OR dataset",
    "country": "international sources from different countries",
    "metadata": "sources with complete date/outlet/type/country metadata",
}
_HINTS = {
    "domain": ["site:edu", "site:gov", "site:org"],
    "outlet": ["independent outlets", "multiple publishers"],
    "year": ["after:2023", "before:2020"],
    "type": ["filetype:pdf", "official report"],
    "country": ["international", "global"],
    "metadata": ["has:date", "has:outlet"],
}

# Fallback only; tab state (sources_state param) is authoritative.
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
    """Return (capped single-line text, was_truncated).

    Local stand-in until gate lands apps._lib.output.cap_field_ex (issue #142).
    """
    if value is None:
        return "", False
    text = " ".join(str(value).split())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, tr


def _cap(value, max_chars: int) -> str:
    return _cap_ex(value, max_chars)[0]


def _parse_threshold(value) -> float:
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
        "source_count": 0, "valid_count": 0, "dimensions": {}, "top_shares": {},
        "flags": [], "flag_count": 0, "balanced": True, "imbalance": "low",
        "metadata_missing": {}, "gaps": [], "gap_queries": [],
        "planner_params": {}, "truncated": False,
    }


def _parse_sources(params: dict, state: dict, max_sources: int):
    """Return (sources, error, truncated)."""
    raw = params.get("sources_json")
    if raw in (None, ""):
        seeded = state.get("sources") if isinstance(state.get("sources"), list) else []
        return [dict(s) for s in seeded if isinstance(s, dict)], "", False
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return None, "sources_json must be a valid JSON array of source objects", False
    if not isinstance(data, list):
        return None, "sources_json must be a JSON array of source objects", False
    if len(data) > _INPUT_SOURCE_CAP:
        return None, f"sources_json has {len(data)} sources (max {_INPUT_SOURCE_CAP})", False
    sources = [dict(s) for s in data[:max_sources] if isinstance(s, dict)]
    if not sources:
        return None, "sources_json must contain at least one source object", False
    return sources, "", len(data) > max_sources


def _infer_type(url: str) -> str:
    low = url.lower()
    if low.endswith(".pdf") or "/pdf/" in low or ".pdf?" in low:
        return "pdf"
    if "arxiv.org" in low:
        return "arxiv"
    if "github.com" in low:
        return "github"
    if "/news/" in low or low.startswith("https://news.") or ".news." in low:
        return "news"
    if "/blog/" in low or ".blogspot." in low or "blog." in low:
        return "blog"
    if ".gov" in low or "official" in low:
        return "official"
    return "unknown"


def _derive(source: dict, field_cap: int):
    """Return (dimension_values, missing_fields) for one valid source."""
    raw_url = str(source.get("url") or "")
    try:
        parsed = urlparse(raw_url)
    except Exception:
        parsed = None
    host = (getattr(parsed, "hostname", None) or "").lower() if parsed else ""
    domain = host[4:] if host.startswith("www.") else host
    domain = _cap(domain, field_cap) or "unknown"

    outlet_raw = source.get("outlet")
    outlet = _cap(outlet_raw, field_cap) if outlet_raw not in (None, "") else ""
    if not outlet:
        outlet = _cap(source.get("title"), field_cap)
    if not outlet:
        outlet = domain if domain != "unknown" else "unknown"

    date_raw = source.get("date")
    m = _YEAR_RE.search(str(date_raw)) if date_raw not in (None, "") else None
    year = m.group(0) if m else "unknown"

    type_raw = source.get("type")
    type_val = _cap(type_raw, field_cap).lower() if type_raw not in (None, "") else ""
    if not type_val:
        type_val = _infer_type(raw_url)

    country_raw = source.get("country")
    country = _cap(country_raw, field_cap).lower() if country_raw not in (None, "") else ""

    values = {
        "domain": domain,
        "outlet": _cap(outlet, field_cap) or "unknown",
        "year": year,
        "type": _cap(type_val, field_cap) or "unknown",
        "country": country or "unknown",
    }
    missing = {
        "date": year == "unknown",
        "outlet": outlet_raw in (None, ""),
        "type": type_raw in (None, ""),
        "country": country_raw in (None, ""),
    }
    return values, missing


def _dimension_summary(values_by_dim: dict, valid_count: int, field_cap: int):
    summary = {}
    for dim in _DIMENSIONS:
        vals = values_by_dim.get(dim, [])
        counts = Counter(vals)
        non_unknown = [(v, c) for v, c in counts.items() if v != "unknown"]
        distinct = len(non_unknown)
        if non_unknown:
            top, top_count = max(non_unknown, key=lambda kv: (kv[1], kv[0]))
        elif counts:
            top, top_count = max(counts.items(), key=lambda kv: (kv[1], kv[0]))
        else:
            top, top_count = "unknown", 0
        share = round(top_count / valid_count, 4) if valid_count else 0.0
        summary[dim] = {
            "distinct": distinct,
            "top": _cap(top, field_cap) or "unknown",
            "top_share": share,
            "present": sum(c for v, c in counts.items() if v != "unknown"),
        }
    return summary


def _make_gap(dim: str, reason: str, query: str, max_chars: int):
    base = query.strip()
    phrase = _FILL.get(dim, "more varied sources")
    text = f"{base} {phrase}".strip() if base else phrase
    text, _tr = _cap_ex(text, max_chars)
    gap = {
        "dimension": dim,
        "reason": _cap(reason, max_chars),
        "query": text,
        "hints": list(_HINTS.get(dim, [])),
    }
    planner = {"op": "add_query", "query": text, "hints": list(_HINTS.get(dim, []))}
    return gap, planner


def execute_source_diversity(params: dict, config: dict, state: dict):
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}

    max_sources = _clamp_int(
        params.get("max_sources", config.get("max_sources", _DEFAULT_MAX_SOURCES)),
        _DEFAULT_MAX_SOURCES, 1, _HARD_MAX_SOURCES,
    )
    max_field = _clamp_int(
        params.get("max_field_chars", config.get("max_field_chars", _DEFAULT_MAX_FIELD)),
        _DEFAULT_MAX_FIELD, 1, _HARD_MAX_FIELD,
    )
    max_gaps = _clamp_int(
        params.get("max_gaps", config.get("max_gaps", _DEFAULT_MAX_GAPS)),
        _DEFAULT_MAX_GAPS, 1, _HARD_MAX_GAPS,
    )
    max_chars = _clamp_int(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )

    op = str(params.get("op") or "audit").strip().lower()
    error = ""
    if op not in _OPS:
        error = f"Unknown op: {op}"

    if not error and op == "clear":
        empty = _empty_state()
        return {
            "success": True, "op": "clear", "source_count": 0, "valid_count": 0,
            "dimensions": {}, "top_shares": {}, "flags": [], "flag_count": 0,
            "balanced": True, "imbalance": "low", "metadata_missing": {},
            "gaps": [], "gap_queries": [], "planner_params": {}, "truncated": False,
            "past_action_summary": "source_diversity: cleared",
            "_state": empty,
        }

    threshold = None
    if not error:
        threshold = _parse_threshold(
            params.get("concentration_threshold",
                       config.get("concentration_threshold", _DEFAULT_THRESHOLD))
        )
        if threshold is None:
            error = "concentration_threshold must be a number between 0 and 1"

    sources = []
    truncated = False
    query = _cap(params.get("query", state.get("query", "")), max_chars)
    if not error:
        sources, parse_err, src_tr = _parse_sources(params, state, max_sources)
        truncated = truncated or src_tr
        if parse_err:
            error = parse_err

    values_by_dim = {d: [] for d in _DIMENSIONS}
    valid = []
    metadata_missing = {"date": 0, "outlet": 0, "type": 0, "country": 0}
    if not error:
        for src in sources:
            raw_url = str(src.get("url") or "")
            try:
                parsed = urlparse(raw_url)
            except Exception:
                parsed = None
            host = getattr(parsed, "hostname", None) or ""
            if not parsed or parsed.scheme not in ("http", "https") or not host:
                continue
            valid.append(src)
            values, missing = _derive(src, max_field)
            for d in _DIMENSIONS:
                values_by_dim[d].append(values[d])
            for k, is_missing in missing.items():
                if is_missing:
                    metadata_missing[k] += 1
        if not valid:
            error = "sources_json has no source with a valid http(s) URL"

    dimensions = {}
    top_shares = {}
    flags = []
    gaps = []
    gap_queries = []
    planner_params = {}
    balanced = True
    imbalance = "low"

    if not error:
        valid_count = len(valid)
        dimensions = _dimension_summary(values_by_dim, valid_count, max_field)
        top_shares = {d: dimensions[d]["top_share"] for d in _DIMENSIONS}

        max_share = max(top_shares.values(), default=0.0)
        if max_share >= 0.8:
            imbalance = "high"
        elif max_share >= threshold:
            imbalance = "medium"
        else:
            imbalance = "low"

        # Concentration flags: top share at or above the threshold.
        for d in _DIMENSIONS:
            dinfo = dimensions[d]
            if dinfo["top_share"] >= threshold and dinfo["present"] > 0:
                share = dinfo["top_share"]
                severity = "high" if (share >= threshold + 0.2 or share >= 0.8) else "medium"
                reason = (
                    f"{d} top value '{dinfo['top']}' holds {share:.0%} "
                    f"(>= {threshold:.0%})"
                )
                flags.append({
                    "dimension": d, "value": dinfo["top"], "share": share,
                    "reason": _cap(reason, max_chars), "severity": severity,
                })

        # Low-variety flag for dimensions that do carry data but only 1-2 values.
        for d in _DIMENSIONS:
            dinfo = dimensions[d]
            if valid_count >= 4 and 0 < dinfo["distinct"] <= 2 and dinfo["present"] > 0:
                if not any(f["dimension"] == d for f in flags):
                    reason = f"{d} has only {dinfo['distinct']} distinct values across {valid_count} sources"
                    flags.append({
                        "dimension": d, "value": dinfo["top"],
                        "share": dinfo["top_share"],
                        "reason": _cap(reason, max_chars), "severity": "low",
                    })

        sev_rank = {"high": 0, "medium": 1, "low": 2}
        flags.sort(key=lambda f: (sev_rank.get(f.get("severity"), 3), -f.get("share", 0), f.get("dimension", "")))
        if len(flags) > _FLAG_CAP:
            flags = flags[:_FLAG_CAP]
            truncated = True
        balanced = not flags

        # One gap per flag, plus a metadata gap when expected fields are absent.
        for f in flags:
            gap, planner = _make_gap(f["dimension"], f["reason"], query, max_chars)
            if len(gaps) >= max_gaps:
                truncated = True
                break
            gaps.append(gap)
            gap_queries.append(planner)

        missing_any = {k: v for k, v in metadata_missing.items() if v > 0}
        if missing_any and len(gaps) < max_gaps:
            names = ", ".join(sorted(missing_any))
            reason = f"missing metadata: {names}"
            gap, planner = _make_gap("metadata", reason, query, max_chars)
            gaps.append(gap)
            gap_queries.append(planner)
        elif missing_any:
            truncated = True

        if gap_queries:
            planner_params = dict(gap_queries[0])

        result = {
            "success": True, "op": "audit", "source_count": len(sources),
            "valid_count": valid_count, "dimensions": dimensions,
            "top_shares": top_shares, "flags": flags, "flag_count": len(flags),
            "balanced": balanced, "imbalance": imbalance,
            "metadata_missing": metadata_missing, "gaps": gaps,
            "gap_queries": gap_queries, "planner_params": planner_params,
            "truncated": bool(truncated),
            "past_action_summary": (
                f"source_diversity: sources={valid_count} balanced={'yes' if balanced else 'no'} "
                f"flags={len(flags)}"
            ),
        }
        result["_state"] = {
            "has_executed": True, "last_op": "audit", "last_error": "",
            "sources": sources, "query": query,
            "source_count": len(sources), "valid_count": valid_count,
            "dimensions": dimensions, "top_shares": top_shares,
            "flags": flags, "flag_count": len(flags), "balanced": balanced,
            "imbalance": imbalance, "metadata_missing": metadata_missing,
            "gaps": gaps, "gap_queries": gap_queries,
            "planner_params": planner_params, "truncated": bool(truncated),
        }
        return result

    summary = f"source_diversity failed: {error}" if error else "source_diversity: audit"
    sources = sources if isinstance(sources, list) else []
    failed_state = _empty_state()
    failed_state.update({
        "has_executed": True, "last_op": op, "last_error": error,
        "sources": sources, "query": query, "truncated": bool(truncated),
    })
    return {
        "success": False, "op": op, "source_count": len(sources), "valid_count": 0,
        "dimensions": {}, "top_shares": {}, "flags": [], "flag_count": 0,
        "balanced": True, "imbalance": "low", "metadata_missing": {},
        "gaps": [], "gap_queries": [], "planner_params": {},
        "truncated": bool(truncated), "error": error,
        "past_action_summary": summary, "_state": failed_state,
    }


def _render_dimensions(state: dict) -> list[str]:
    lines = []
    dims = state.get("dimensions") if isinstance(state.get("dimensions"), dict) else {}
    for d in _DIMENSIONS:
        info = dims.get(d) if isinstance(dims.get(d), dict) else {}
        lines.append(
            f"  {d}: {info.get('top', '-')} ({info.get('top_share', 0):.0%}, "
            f"distinct={info.get('distinct', 0)})"
        )
    return lines


def generate_source_diversity_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = params.get("sources_state") if isinstance(params.get("sources_state"), dict) else {}
    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    flags = state.get("flags") if isinstance(state.get("flags"), list) else []
    gaps = state.get("gaps") if isinstance(state.get("gaps"), list) else []
    planner = state.get("planner_params") if isinstance(state.get("planner_params"), dict) else {}
    source_count = state.get("source_count", 0)
    valid_count = state.get("valid_count", 0)
    balanced = bool(state.get("balanced", True))
    imbalance = _cap(state.get("imbalance"), 20) or "low"
    truncated = bool(state.get("truncated"))

    result = None
    if has_executed:
        result = {
            "success": not last_error, "error": last_error,
            "source_count": source_count, "valid_count": valid_count,
            "balanced": balanced, "imbalance": imbalance,
            "dimensions": state.get("dimensions", {}),
            "flags": flags, "gaps": gaps, "planner_params": planner,
        }

    request_lines = [
        f"  Sources: {valid_count}/{source_count}  Balanced: {'yes' if balanced else 'no'}  "
        f"Imbalance: {imbalance}",
    ]
    if truncated:
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(res: dict):
        lines = []
        lines.append("  Dimensions:")
        lines.extend(_render_dimensions(res))
        if res.get("flags"):
            lines.append("  Concentration flags:")
            for f in res["flags"][:_FLAG_LINES]:
                lines.append(
                    f"    - {f.get('dimension', '')}: {f.get('value', '')} "
                    f"({f.get('share', 0):.0%}, {f.get('severity', '')})"
                )
        else:
            lines.append("  Concentration flags: none")
        if res.get("gaps"):
            lines.append("  Gap-filling queries:")
            for i, g in enumerate(res["gaps"][:_GAP_LINES], 1):
                lines.append(f"    {i}. [{g.get('dimension', '')}] {g.get('query', '')}")
        if res.get("planner_params"):
            lines.append(f"  Next: {json.dumps(res['planner_params'], ensure_ascii=False)}")
        return lines

    rendered = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"sources_json": '
        '"[{\\"id\\":\\"s1\\",\\"url\\":\\"https://a.example/x\\"},'
        '{\\"id\\":\\"s2\\",\\"url\\":\\"https://a.example/y\\",'
        '\\"date\\":\\"2025-03-01\\"}]", "query": "throughput benchmarks"}.',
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
        if isinstance(params, dict) and isinstance(params.get("sources_state"), dict):
            return params["sources_state"]
    return {}


class SourceDiversityHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_source_diversity_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("sources_state")
        if not isinstance(state, dict) or not state:
            state = _tab_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
        if not state:
            state = _STATE.get(key, {})

        result = execute_source_diversity(params, config=config, state=state)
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
                    "sources_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"source_diversity: {result.get('op', 'audit')}"
        )
