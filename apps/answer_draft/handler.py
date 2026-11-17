from __future__ import annotations

import importlib
import json
import urllib.parse
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "answer_draft"
_OPS = {"init", "add_source", "add_claim", "render", "clear"}
_DEFAULT_MAX_CLAIMS = 12
_MAX_MAX_CLAIMS = 30
_DEFAULT_MAX_SOURCES = 12
_MAX_MAX_SOURCES = 30
_DEFAULT_MAX_DRAFT_CHARS = 2000
_MAX_MAX_DRAFT_CHARS = 4000
_TEXT_CHARS = 400
_TITLE_CHARS = 200
_ID_CHARS = 40
_URL_CHARS = 500
_INTERFACE_LINES = 50
_DRAFT_LINES = 25

# Per-agent canonical draft state. The harness rebuilds the action dict on
# every execute (both simulator and AgentRunner), so stored tab params are NOT
# fed back into execute() — they are only rendered by generate_interface().
# Keep the canonical state here, keyed by agent_id, and echo it to _update_tabs
# so a human can observe it in the tab (the query_planner pattern). Explicit
# sources/claims/title params always win (lets a human seed or transplant state
# via the simulator).
_DRAFTS: dict[str, dict] = {}


def _draft_key(agent_id) -> str:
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
    return " ".join(str(value).split())[:limit]


def _norm_id(value) -> str:
    """Source-id dedupe key: stripped, casefolded, whitespace-collapsed."""
    return " ".join(str(value or "").casefold().split())


def _norm_url(value) -> str:
    """URL dedupe key: scheme/host/path only (scheme+host+fragment/trailing-slash
    normalized, tracking query dropped) so cosmetic differences collapse."""
    url = str(value or "").strip()
    if not url:
        return ""
    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        path = (parsed.path or "").rstrip("/")
        return f"{parsed.scheme.lower()}://{host}{path}".rstrip("/")
    except Exception:
        return url.casefold()


def _split_ids(value) -> list[str]:
    if isinstance(value, str):
        items = value.split(",")
    elif isinstance(value, (list, tuple)):
        items = [str(x) for x in value]
    else:
        items = []
    return [str(x).strip() for x in items if str(x).strip()][:20]


def _normalize_sources(raw, max_sources: int) -> list[dict]:
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    seen_ids: set[str] = set()
    seen_urls: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        sid = _cap(item.get("id") or item.get("source_id"), _ID_CHARS)
        if not sid:
            continue
        url = _cap(item.get("url"), _URL_CHARS)
        title = _cap(item.get("title") or item.get("source_title"), _TITLE_CHARS) or sid
        nk, nurl = _norm_id(sid), _norm_url(url)
        if nk in seen_ids or (nurl and nurl in seen_urls):
            continue
        seen_ids.add(nk)
        if nurl:
            seen_urls.add(nurl)
        out.append({"id": sid, "url": url, "title": title})
        if len(out) >= max_sources:
            break
    return out


def _normalize_claims(raw, max_claims: int) -> list[dict]:
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        text, _tr, _n = truncate_text(
            item.get("text") or item.get("claim"), max_chars=_TEXT_CHARS
        )
        text = " ".join(str(text).split())
        if not text:
            continue
        out.append({"text": text, "source_ids": _split_ids(
            item.get("source_ids") if item.get("source_ids") is not None
            else item.get("source_id")
        )})
        if len(out) >= max_claims:
            break
    return out


def _render(title: str, sources: list[dict], claims: list[dict]) -> tuple[list[str], list[int]]:
    """Build the cited answer lines + 1-based indexes of unsupported claims."""
    id_to_num: dict[str, int] = {}
    source_lines: list[str] = []
    for idx, source in enumerate(sources, 1):
        id_to_num[_norm_id(source["id"])] = idx
        line = f"[{idx}] {source['title']}"
        if source.get("url"):
            line += f" — {source['url']}"
        source_lines.append(line)

    claim_lines: list[str] = []
    unsupported: list[int] = []
    for idx, claim in enumerate(claims, 1):
        nums: list[int] = []
        for sid in claim.get("source_ids", []):
            num = id_to_num.get(_norm_id(sid))
            if num is not None and num not in nums:
                nums.append(num)
        markers = "".join(f"[{num}]" for num in nums)
        if markers:
            claim_lines.append(f"{idx}. {claim['text']} {markers}")
        else:
            claim_lines.append(f"{idx}. {claim['text']} [unsupported]")
            unsupported.append(idx)

    lines: list[str] = []
    if title:
        lines.append(title)
    lines.append("Answer:")
    lines.extend(claim_lines or ["(no claims yet)"])
    lines.append("Sources:")
    lines.extend(source_lines or ["(none)"])
    return lines, unsupported


def _draft_text(title: str, sources: list[dict], claims: list[dict], max_chars: int):
    lines, unsupported = _render(title, sources, claims)
    draft, truncated, _total_lines, _total_chars = truncate_lines(
        "\n".join(lines), max_lines=1000, max_chars=max_chars
    )
    return draft, unsupported, truncated


def _live_fields(params: dict, max_sources: int, max_claims: int) -> Optional[dict]:
    """Best-effort live read via the accepted apps/_lib/tabs.py helper, if landed.
    Only allowlisted evidence fields are folded in; offline state is the fallback.
    Never duck-types core internals."""
    agent_id = params.get("agent_id")
    tab_label = params.get("tab_label") or params.get("_tab_label")
    if not agent_id or not tab_label:
        return None
    try:
        mod = importlib.import_module("apps._lib.tabs")
    except Exception:
        return None
    fn = None
    for name in ("read_tab_fields", "read_tab", "get_tab"):
        candidate = getattr(mod, name, None)
        if callable(candidate):
            fn = candidate
            break
    if fn is None:
        return None
    try:
        try:
            data = fn(tab_label, agent_id=str(agent_id))
        except TypeError:
            data = fn(tab_label)
    except Exception:
        return None
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:
            return None
    if not isinstance(data, dict):
        return None

    sources: list[dict] = []
    claims: list[dict] = []
    for item in data.get("sources") or []:
        if isinstance(item, dict) and (item.get("id") or item.get("source_id")):
            sources.append({
                "id": item.get("id") or item.get("source_id"),
                "url": item.get("url", ""),
                "title": item.get("title") or item.get("source_title") or item.get("source_id"),
            })
    for item in data.get("claims") or []:
        if isinstance(item, dict) and (item.get("claim") or item.get("text")):
            claims.append({
                "text": item.get("claim") or item.get("text"),
                "source_ids": item.get("source_ids") or item.get("source_id") or [],
            })
    # Allowlisted top-level single fields from an open evidence tab.
    if data.get("claim") or data.get("text"):
        claims.append({
            "text": data.get("claim") or data.get("text"),
            "source_ids": data.get("source_ids") or data.get("source_id") or [],
        })
    if data.get("source_id") and data.get("url"):
        sources.append({
            "id": data["source_id"],
            "url": data["url"],
            "title": data.get("source_title") or data.get("title") or data["source_id"],
        })
    if not sources and not claims:
        return None
    return {
        "sources": _normalize_sources(sources[:max_sources], max_sources),
        "claims": _normalize_claims(claims[:max_claims], max_claims),
    }


def execute_answer_draft(
    params: dict,
    config: Optional[dict] = None,
    state: Optional[dict] = None,
    live: Optional[dict] = None,
) -> dict:
    config = config if isinstance(config, dict) else {}
    state = state if isinstance(state, dict) else {}
    op = str(params.get("op") or "render").strip().lower()
    max_sources = _coerce_int(
        params.get("max_sources", config.get("max_sources", _DEFAULT_MAX_SOURCES)),
        _DEFAULT_MAX_SOURCES, 1, _MAX_MAX_SOURCES,
    )
    max_claims = _coerce_int(
        params.get("max_claims", config.get("max_claims", _DEFAULT_MAX_CLAIMS)),
        _DEFAULT_MAX_CLAIMS, 1, _MAX_MAX_CLAIMS,
    )
    max_draft_chars = _coerce_int(
        config.get("max_draft_chars", _DEFAULT_MAX_DRAFT_CHARS),
        _DEFAULT_MAX_DRAFT_CHARS, 100, _MAX_MAX_DRAFT_CHARS,
    )

    title = _cap(params.get("title") if "title" in params else state.get("title"), _TITLE_CHARS)
    sources = _normalize_sources(
        params.get("sources") if isinstance(params.get("sources"), list) else state.get("sources"),
        max_sources,
    )
    claims = _normalize_claims(
        params.get("claims") if isinstance(params.get("claims"), list) else state.get("claims"),
        max_claims,
    )
    original = {
        "title": title,
        "sources": [dict(s) for s in sources],
        "claims": [dict(c) for c in claims],
    }
    error = ""

    if op not in _OPS:
        error = f"Unknown op: {op}"
    elif op == "init":
        new_title = _cap(params.get("title"), _TITLE_CHARS)
        if not new_title and not sources and not claims:
            error = "title or a sources/claims seed is required for op=init"
        else:
            title = new_title
    elif op == "add_source":
        sid = _cap(params.get("source_id") or params.get("id"), _ID_CHARS)
        url = _cap(params.get("url"), _URL_CHARS)
        if not sid:
            error = "source_id is required for op=add_source"
        elif any(_norm_id(s["id"]) == _norm_id(sid) for s in sources):
            error = f"duplicate source: {sid}"
        elif url and any(_norm_url(s["url"]) == _norm_url(url) for s in sources if s.get("url")):
            error = "duplicate source url"
        else:
            sources.append({
                "id": sid,
                "url": url,
                "title": _cap(params.get("source_title") or title, _TITLE_CHARS) or sid,
            })
            if len(sources) > max_sources:
                sources = sources[-max_sources:]
    elif op == "add_claim":
        text, _tr, _n = truncate_text(params.get("claim") or params.get("text"), max_chars=_TEXT_CHARS)
        text = " ".join(str(text).split())
        if not text:
            error = "claim text is required for op=add_claim"
        else:
            claims.append({"text": text, "source_ids": _split_ids(params.get("source_ids", ""))})
            if len(claims) > max_claims:
                claims = claims[-max_claims:]
    elif op == "clear":
        title, sources, claims = "", [], []
    # op == "render": no mutation

    if error:
        title, sources, claims = original["title"], original["sources"], original["claims"]

    render_sources = live.get("sources", sources) if isinstance(live, dict) else sources
    render_claims = live.get("claims", claims) if isinstance(live, dict) else claims
    draft, unsupported, truncated = _draft_text(title, render_sources, render_claims, max_draft_chars)

    result = {
        "success": not error,
        "op": op,
        "title": title,
        "draft": draft,
        "sources": sources,
        "claims": claims,
        "claim_count": len(claims),
        "source_count": len(sources),
        "unsupported": unsupported,
        "truncated": truncated,
        "past_action_summary": (
            f"answer_draft: {op} -> claims={len(claims)} sources={len(sources)} "
            f"unsupported={len(unsupported)}"
        ),
    }
    if error:
        result["error"] = error
    return result


def generate_answer_draft_interface(params: dict, tab_label: Optional[str] = None) -> str:
    max_sources = _coerce_int(params.get("max_sources"), _DEFAULT_MAX_SOURCES, 1, _MAX_MAX_SOURCES)
    max_claims = _coerce_int(params.get("max_claims"), _DEFAULT_MAX_CLAIMS, 1, _MAX_MAX_CLAIMS)
    sources = _normalize_sources(params.get("sources"), max_sources)
    claims = _normalize_claims(params.get("claims"), max_claims)
    title = _cap(params.get("title"), _TITLE_CHARS)
    last_op = str(params.get("last_op") or "")
    last_error = params.get("last_error") or ""
    draft, unsupported, _tr = _draft_text(title, sources, claims, _DEFAULT_MAX_DRAFT_CHARS)

    result = None
    if sources or claims or title or last_op:
        result = {"success": not last_error, "draft": draft, "unsupported": unsupported,
                  "error": last_error}

    def success_lines(res: dict):
        lines: list[str] = []
        if res.get("error"):
            lines.append(f"  Error: {res['error']}")
        for line in res["draft"].splitlines()[:_DRAFT_LINES]:
            lines.append(f"  {line}" if line else "")
        lines.append(f"  unsupported: {res['unsupported']}")
        return lines

    request_lines = [
        f"  Title: {title or '(not set)'}",
        f"  Sources: {len(sources)}  Claims: {len(claims)}  Unsupported: {len(unsupported)}",
        "",
    ]
    rendered = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"op": "add_claim", "claim": "...", "source_ids": "S1"}.',
    )
    out, _truncated, _lines, _chars = truncate_lines(rendered, max_lines=_INTERFACE_LINES)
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


class AnswerDraftHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_answer_draft_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        config = _app_config_from(params, self)
        key = _draft_key(agent_id)
        state = _DRAFTS.get(key, {})
        live = None
        if str(params.get("op") or "render").strip().lower() == "render":
            live = _live_fields(
                params,
                _coerce_int(config.get("max_sources", _DEFAULT_MAX_SOURCES), _DEFAULT_MAX_SOURCES, 1, _MAX_MAX_SOURCES),
                _coerce_int(config.get("max_claims", _DEFAULT_MAX_CLAIMS), _DEFAULT_MAX_CLAIMS, 1, _MAX_MAX_CLAIMS),
            )
        result = execute_answer_draft(params, config=config, state=state, live=live)

        _DRAFTS[key] = {
            "title": result["title"],
            "sources": result["sources"],
            "claims": result["claims"],
            "last_op": result["op"],
            "last_error": result.get("error", ""),
        }

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "title": result["title"],
                    "sources": result["sources"],
                    "claims": result["claims"],
                    "last_op": result["op"],
                    "last_error": result.get("error", ""),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"answer_draft: {result.get('op', 'render')}"
        )
