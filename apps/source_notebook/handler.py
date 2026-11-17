from __future__ import annotations

import urllib.parse
from typing import Optional

from apps._lib.interface import build_interface, join_lines
from apps._lib.output import truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "source_notebook"
_DEFAULT_MAX_SOURCES = 25
_MAX_MAX_SOURCES = 50
_INTERFACE_LINES = 50
_FIELD_CAPS = {"url": 300, "title": 120, "claim": 240, "quote": 240, "tags": 120}
_TRACKING_PARAMS = {
    "fbclid", "gclid", "dclid", "msclkid", "igshid",
    "mc_cid", "mc_eid", "ref", "ref_src", "source",
}
_OPS = {"add", "visit", "remove", "list", "draft", "clear"}

# Per-agent ledger state. The harness rebuilds the action dict on every execute
# (both simulator and AgentRunner), so stored tab params are NOT fed back into
# execute(); they are only rendered by generate_interface(). Keep the canonical
# ledger here, keyed by agent_id, and echo it to _update_tabs so the human/agent
# can observe it in the tab. An explicit `sources` param always wins (lets a
# human seed or transplant a ledger via the simulator).
_LEDGERS: dict[str, dict] = {}


def _ledger_key(agent_id) -> str:
    return str(agent_id or "")


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _cap(value, limit: int) -> str:
    if value is None:
        return ""
    text = " ".join(str(value).split())
    return text[:limit]


def _is_http_url(url: str) -> bool:
    try:
        parts = urllib.parse.urlsplit((url or "").strip())
    except Exception:
        return False
    return parts.scheme.lower() in ("http", "https") and bool(parts.netloc)


def _url_key(url: str) -> str:
    """Dedupe key: lowercase scheme/host, drop fragment, trailing slash, tracking params."""
    try:
        parts = urllib.parse.urlsplit((url or "").strip())
    except Exception:
        return ""
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return ""
    pairs = []
    try:
        for key, value in urllib.parse.parse_qsl(parts.query, keep_blank_values=True):
            low = key.lower()
            if low.startswith("utm_") or low in _TRACKING_PARAMS:
                continue
            pairs.append((key, value))
    except Exception:
        pass
    return urllib.parse.urlunsplit((
        parts.scheme.lower(),
        parts.netloc.lower(),
        parts.path.rstrip("/"),
        urllib.parse.urlencode(sorted(pairs)),
        "",
    ))


def _normalize_sources(raw) -> list[dict]:
    if not isinstance(raw, list):
        return []
    rows: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        url = _cap(item.get("url"), _FIELD_CAPS["url"])
        if not url:
            continue
        rows.append({
            "url": url,
            "title": _cap(item.get("title"), _FIELD_CAPS["title"]),
            "claim": _cap(item.get("claim"), _FIELD_CAPS["claim"]),
            "quote": _cap(item.get("quote"), _FIELD_CAPS["quote"]),
            "tags": _cap(item.get("tags"), _FIELD_CAPS["tags"]),
            "visited": bool(item.get("visited")),
        })
    return rows


def _stats(sources: list[dict]) -> tuple[int, int, str]:
    total = len(sources)
    visited = sum(1 for row in sources if row["visited"])
    next_unvisited = next((row["url"] for row in sources if not row["visited"]), "")
    return total, visited, next_unvisited


def _host(url: str) -> str:
    try:
        return urllib.parse.urlsplit(url).netloc or "(unknown)"
    except Exception:
        return "(unknown)"


def _build_draft(sources: list[dict], title, max_sources: int) -> str:
    lines = [f"# {_cap(title, 120) or 'Findings'}", ""]
    for index, row in enumerate(sources[:max_sources], 1):
        lines.append(f"[{index}] {row['title'] or '(untitled)'} — {row['url']}")
        lines.append(f"    Claim: {row['claim'] or '(none)'}")
        if row["quote"]:
            lines.append(f'    Quote: "{row["quote"]}"')
        if row["tags"]:
            lines.append(f"    Tags: {row['tags']}")
        if not row["visited"]:
            lines.append("    (unvisited)")
        lines.append("")
    draft, _, _ = truncate_text(join_lines(lines), max_chars=4000)
    return draft


def execute_source_notebook(
    params: dict, config: Optional[dict] = None, state: Optional[dict] = None
) -> dict:
    config = config if isinstance(config, dict) else {}
    state = state if isinstance(state, dict) else {}
    op = str(params.get("op") or "list").strip().lower()
    max_sources = _coerce_int(
        params.get("max_sources", config.get("max_sources", _DEFAULT_MAX_SOURCES)),
        _DEFAULT_MAX_SOURCES, 1, _MAX_MAX_SOURCES,
    )
    incoming = params.get("sources")
    sources = _normalize_sources(incoming if isinstance(incoming, list) else state.get("sources"))
    original = [dict(row) for row in sources]
    duplicate = False
    error = ""
    draft_text = ""

    if op not in _OPS:
        error = f"Unknown op: {op}"
    elif op == "add":
        url = _cap(params.get("url"), _FIELD_CAPS["url"])
        if not _is_http_url(url):
            error = "A valid http(s) url is required for op=add"
        else:
            key = _url_key(url)
            match = next((i for i, row in enumerate(sources)
                          if _url_key(row["url"]) == key), None)
            if match is not None:
                duplicate = True
                extra_tags = _cap(params.get("tags"), _FIELD_CAPS["tags"])
                if extra_tags:
                    merged = [t.strip() for t in sources[match]["tags"].split(",") if t.strip()]
                    for tag in extra_tags.split(","):
                        tag = tag.strip()
                        if tag and tag not in merged:
                            merged.append(tag)
                    sources[match]["tags"] = ",".join(merged)[:_FIELD_CAPS["tags"]]
            else:
                sources.append({
                    "url": url,
                    "title": _cap(params.get("title"), _FIELD_CAPS["title"]),
                    "claim": _cap(params.get("claim"), _FIELD_CAPS["claim"]),
                    "quote": _cap(params.get("quote"), _FIELD_CAPS["quote"]),
                    "tags": _cap(params.get("tags"), _FIELD_CAPS["tags"]),
                    "visited": False,
                })
                if len(sources) > max_sources:
                    sources = sources[-max_sources:]
    elif op == "visit":
        index = _coerce_int(params.get("index"), 0, 0, 10 ** 9)
        url = _cap(params.get("url"), _FIELD_CAPS["url"])
        row = None
        if index >= 1:
            if index <= len(sources):
                row = sources[index - 1]
            else:
                error = f"index {index} out of range (1..{len(sources)})"
        elif url:
            key = _url_key(url)
            row = next((r for r in sources if _url_key(r["url"]) == key), None)
            if row is None:
                error = f"url not found in notebook: {url}"
        else:
            error = "op=visit needs index (1-based) or url"
        if row is not None:
            row["visited"] = True
    elif op == "remove":
        index = _coerce_int(params.get("index"), 0, 0, 10 ** 9)
        if 1 <= index <= len(sources):
            sources.pop(index - 1)
        else:
            error = f"index {index} out of range (1..{len(sources)})"
    elif op == "clear":
        sources = []
    elif op == "draft":
        draft_text = _build_draft(sources, params.get("draft_title"), max_sources)
    # op == "list": no mutation

    if error:
        sources = original  # invalid op/index/url leaves the ledger untouched

    total, visited_count, next_unvisited = _stats(sources)
    result = {
        "success": not error,
        "op": op,
        "sources": sources,
        "total": total,
        "visited_count": visited_count,
        "next_unvisited": next_unvisited,
        "duplicate": duplicate,
        "draft": draft_text,
        "past_action_summary": (
            f"source_notebook: {op} -> {total}, {visited_count} visited"
            + (" (duplicate)" if duplicate else "")
            + (f" (error: {error})" if error else "")
        ),
    }
    if error:
        result["error"] = error
    return result


def _cap_lines(lines: list[str], limit: int = _INTERFACE_LINES) -> list[str]:
    if len(lines) <= limit:
        return lines
    return lines[: limit - 1] + [f"  ... ({len(lines) - limit + 1} more lines omitted)"]


def generate_source_notebook_interface(
    params: dict,
    tab_label: Optional[str] = None,
) -> str:
    sources = _normalize_sources(params.get("sources"))
    last_op = str(params.get("last_op") or "")
    stored_draft = params.get("draft") or ""
    last_error = params.get("last_error") or ""
    total, visited_count, next_unvisited = _stats(sources)

    result = None
    if sources or last_op:
        result = {
            "success": True,
            "sources": sources,
            "total": total,
            "visited_count": visited_count,
            "next_unvisited": next_unvisited,
            "draft": stored_draft,
            "last_op": last_op,
            "error": last_error,
        }

    def success_lines(res: dict):
        lines: list[str] = []
        if res.get("error"):
            lines.append(f"  Error: {res['error']}")
        if res.get("last_op") == "draft" and res.get("draft"):
            lines.append("  Draft:")
            lines.extend("  " + line for line in str(res["draft"]).splitlines())
            return lines
        lines.append(f"  Next: {res.get('next_unvisited') or '(none)'}")
        for index, row in enumerate(res["sources"], 1):
            mark = "x" if row["visited"] else " "
            snippet = row["claim"] or row["title"] or "(no claim)"
            lines.append(f"  [{mark}] {index}. {_host(row['url'])} — {snippet}")
        return lines

    rendered = build_interface(
        _APP_ID,
        tab_label,
        [f"  Sources: {total} ({visited_count} visited)"],
        result,
        success_lines,
        'Not executed yet. Run execute with {"op": "add", "url": "https://example.org/a"}.',
    )
    return join_lines(_cap_lines(rendered.splitlines()))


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


class SourceNotebookHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_source_notebook_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        config = _app_config_from(params, self)
        key = _ledger_key(agent_id)
        state = _LEDGERS.get(key, {})
        result = execute_source_notebook(params, config=config, state=state)

        draft_for_tab = result.get("draft") or ""
        if result.get("op") != "draft":
            draft_for_tab = state.get("draft") or params.get("draft") or ""
        last_op = result.get("op") or "list"
        last_error = result.get("error", "")

        # Persist the canonical ledger per agent (in-memory, bounded by max_sources).
        _LEDGERS[key] = {
            "sources": result["sources"],
            "draft": draft_for_tab,
            "last_op": last_op,
            "last_error": last_error,
        }

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            # Echo state to this app's own tab so generate_interface() can render it.
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "sources": result["sources"],
                    "last_op": last_op,
                    "draft": draft_for_tab,
                    "last_error": last_error,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"source_notebook: {result.get('op', 'list')} -> {result.get('total', 0)}"
        )
