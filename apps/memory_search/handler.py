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
    status_open,
    tab_result,
)
from core.app.app_manager import AppHandler
from apps._lib.output import mark_truncated

_VALID_TIERS = ("notes", "diary", "past_actions")
_DEFAULT_MAX_RESULTS = 20
_MAX_MAX_RESULTS = 100
_DEFAULT_SNIPPET = 200
_MAX_SNIPPET = 600
_MAX_INTERFACE_LINES = 50
_MAX_QUERY_CHARS = 500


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
    per_tier_cap = min(max(max_results * 5, 50), 500)

    for tier in tiers:
        for label, text, created in ctx.get_memory_tiers(agent_id, tier, per_tier_cap):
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
    lines = [app_header("memory_search", tab_label), status_open(), ""]

    if result is None:
        result = tab_result(params)

    query = params.get("query") or (result or {}).get("query") or ""
    tiers = (result or {}).get("tiers") or params.get("tiers") or "all"
    if query:
        lines.append(f"  Query: {query}" + (f"  Tiers: {tiers}" if tiers and tiers != "all" else ""))
    else:
        lines.append("  Tiers: " + str(tiers))

    if result and result.get("success"):
        lines.append(f"  Matches: {result.get('match_count', 0)}"
                     + (f" (showing {result.get('returned_count', 0)})" if result.get("truncated") else ""))
        for m in result.get("matches", []):
            lines.append(f"  [{m.get('tier', '?')}] {m.get('label', '')}")
            lines.append(f"    {m.get('snippet', '')}")
        if not result.get("matches"):
            lines.append("  (no matches)")
    elif result:
        lines.append(error_line(result))
    else:
        lines.append(not_executed('Run execute with {"query": "..."} to search memory.'))

    if len(lines) > _MAX_INTERFACE_LINES:
        lines = lines[:_MAX_INTERFACE_LINES - 1] + [
            f"  ... ({len(lines) - _MAX_INTERFACE_LINES + 1} more lines truncated)"
        ]
    return join_lines(lines)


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
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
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
