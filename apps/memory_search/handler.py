"""FTS-style search over an agent's built-in memory tiers.

Extension-only: the only core import is AppHandler. All three memory-tier reads
go through the controlled ``AppHandlerContext.get_memory_tiers`` accessor
(issue #134), which delegates to the authoritative core notes/diary/past-action
services. No private ``_svc`` handle and no hardcoded core table names live in
this app, so search results stay in sync with the canonical memory tabs.
"""
from __future__ import annotations

from typing import Optional

from apps._lib.interface import (
    app_header,
    error_line,
    join_lines,
    not_executed,
    tab_result,
)
from core.app.app_manager import AppHandler
from apps._lib.output import mark_truncated, cap_lines

_VALID_TIERS = ("notes", "diary", "past_actions")
_DEFAULT_MAX_RESULTS = 20
_MAX_MAX_RESULTS = 100
_DEFAULT_SNIPPET = 200
_MAX_SNIPPET = 600
_MAX_INTERFACE_LINES = 50
_MAX_QUERY_CHARS = 500

# Issue #274: the model-supplied query is re-rendered verbatim on every
# rebuild. Cap the echoed line; the full value stays in params/result.
# Issue #278: snippets are model-sized (up to 600 chars x 100 matches) behind
# a line-only cap. Bound each rendered line (mirroring web_search's 240-char
# snippet render budget) and the total interface chars; persistence keeps
# only the rendered subset (see execute below).
_MAX_REQUEST_LINE = 200
_MAX_RENDER_LINE = 240
_MAX_INTERFACE_CHARS = 8000
_MAX_PERSIST_MATCHES = 25


def _req_line(value) -> str:
    text = str(value or "")
    if len(text) <= _MAX_REQUEST_LINE:
        return text
    return text[:_MAX_REQUEST_LINE] + f"... ({len(text)} chars)"


def _cap_line(value, cap: int = _MAX_RENDER_LINE) -> str:
    text = str(value or "")
    if len(text) <= cap:
        return text
    return text[:cap] + f"... ({len(text)} chars)"


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _parse_tiers(value, app_config: Optional[dict]) -> list[str]:
    raw = value
    if raw in (None, "", "all"):
        raw = (app_config or {}).get("tiers", "all")
    if isinstance(raw, (list, tuple)):
        items = [str(x).strip().lower() for x in raw]
    else:
        items = [x.strip().lower() for x in str(raw or "").split(",")]
    if "all" in items or not items:
        return list(_VALID_TIERS)
    return [t for t in _VALID_TIERS if t in items]


def _snippet(text: str, terms: list[str], max_chars: int) -> tuple[str, bool]:
    flat = " ".join(text.split())
    lower = flat.lower()
    positions = [lower.find(t) for t in terms if t]
    positions = [p for p in positions if p >= 0]
    start = max(0, min(positions) - max_chars // 4) if positions else 0
    piece = flat[start:start + max_chars]
    out = ("…" if start > 0 else "") + piece + ("…" if start + max_chars < len(flat) else "")
    return out, bool(positions) and start + max_chars < len(flat)


def search_memory(
    ctx,
    agent_id: str,
    query: str,
    tiers: Optional[list[str]],
    max_results: int,
    snippet_chars: int,
    per_tier_cap: int = 100,
) -> dict:
    query = (query or "").strip()
    if not query:
        return {"success": False, "error": "query is required"}
    if len(query) > _MAX_QUERY_CHARS:
        query = query[:_MAX_QUERY_CHARS]

    tiers = tiers or list(_VALID_TIERS)
    max_results = _clamp_int(max_results, _DEFAULT_MAX_RESULTS, 1, _MAX_MAX_RESULTS)
    snippet_chars = _clamp_int(snippet_chars, _DEFAULT_SNIPPET, 40, _MAX_SNIPPET)
    terms = sorted({t for t in query.lower().split() if t})

    matches: list[dict] = []
    total = 0
    truncated = False
    # Issue #433: scan depth is a declared admin cap, not derived from
    # max_results. A tier that returns exactly the cap may hold more —
    # say so instead of silently scanning only the newest entries.
    per_tier_cap = _clamp_int(per_tier_cap, 100, 1, 500)

    for tier in tiers:
        tier_rows = ctx.get_memory_tiers(agent_id, tier, per_tier_cap) or []
        if len(tier_rows) >= per_tier_cap:
            truncated = True
        for label, text, created in tier_rows:
            low = text.lower()
            if not all(t in low for t in terms):
                continue
            total += 1
            if len(matches) >= max_results:
                truncated = True
                continue
            snippet, snip_trunc = _snippet(text, terms, snippet_chars)
            matches.append({
                "tier": tier,
                "label": label,
                "snippet": snippet,
                "created": created,
            })
            truncated = truncated or snip_trunc

    result = {
        "success": True,
        "query": query,
        "agent_id": agent_id,
        "tiers": ",".join(tiers),
        "matches": matches,
        "match_count": total,
        "returned_count": len(matches),
        "truncated": truncated,
    }
    plural = "match" if total == 1 else "matches"
    result["past_action_summary"] = mark_truncated(
        f"Memory search '{query}' across {','.join(tiers)} -> {total} {plural}",
        truncated
    )
    return result


def generate_memory_search_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    lines = [app_header("memory_search", tab_label), ""]

    if result is None:
        result = tab_result(params)

    # Issue #274: prefer the already-capped search query over raw params so
    # the pre-execute render cannot echo an unbounded model string.
    query = (result or {}).get("query") or params.get("query") or ""
    tiers = (result or {}).get("tiers") or params.get("tiers") or "all"
    if query:
        lines.append(f"  Query: {_req_line(query)}" + (f"  Tiers: {tiers}" if tiers and tiers != "all" else ""))
    else:
        lines.append("  Tiers: " + str(tiers))

    if result and result.get("success"):
        lines.append(f"  Matches: {result.get('match_count', 0)}"
                     + (f" (showing {result.get('returned_count', 0)})" if result.get("truncated") else ""))
        match_lines = []
        for m in result.get("matches", []):
            match_lines.append(f"  [{m.get('tier', '?')}] {_req_line(m.get('label', ''))}")
            match_lines.append(f"    {_cap_line(m.get('snippet', ''))}")
        # Issue #278: total character budget over the match list, not just a
        # line count — every line's width is model-controlled.
        budget = _MAX_INTERFACE_CHARS - len("\n".join(lines))
        used = 0
        kept = []
        for ln in match_lines:
            if kept and used + len(ln) + 1 > budget:
                break
            kept.append(ln)
            used += len(ln) + 1
        lines.extend(kept)
        if len(kept) < len(match_lines):
            lines.append(f"  ... ({len(match_lines) - len(kept)} more lines hidden by interface budget)")
        if not result.get("matches"):
            lines.append("  (no matches)")
    elif result:
        lines.append(error_line(result))
    else:
        lines.append(not_executed('Run execute with {"query": "..."} to search memory.'))

    # Issue #564: shared line-cap helper; rendered marker is unchanged.
    return join_lines(cap_lines(lines, _MAX_INTERFACE_LINES))


class MemorySearchHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_memory_search_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        if self.ctx is None:
            return {
                "success": False,
                "error": "Memory service unavailable (no handler context)",
                "past_action_summary": "Memory search failed: no handler context",
            }
        app_config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        result = search_memory(
            self.ctx,
            params.get("agent_id", ""),
            params.get("query", ""),
            _parse_tiers(params.get("tiers"), app_config),
            params.get("max_results", app_config.get("max_results", _DEFAULT_MAX_RESULTS)),
            params.get("snippet_chars", app_config.get("snippet_chars", _DEFAULT_SNIPPET)),
            params.get("per_tier_cap", app_config.get("per_tier_cap", 100)),
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            # Issue #278: persist only the rendered subset of matches plus the
            # counts, not the full (up to ~60KB) list — tab params are
            # re-read on every context rebuild. Snippets are shaped to the
            # same render cap so stored text matches displayed text. The full
            # list stays in the in-turn execute result.
            matches = stored.get("matches") or []
            shaped = []
            for m in matches[:_MAX_PERSIST_MATCHES]:
                m = dict(m)
                m["snippet"] = _cap_line(m.get("snippet", ""))
                shaped.append(m)
            if len(matches) > _MAX_PERSIST_MATCHES:
                stored["truncated"] = True
            stored["matches"] = shaped
            result["_update_tabs"] = [{
                "app_id": "memory_search",
                "tab_label": tab_label,
                "params": {"result": stored},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or f"Memory search '{params.get('query', '')}'"
        return f"Memory search failed: {result.get('error', 'unknown error')}"
