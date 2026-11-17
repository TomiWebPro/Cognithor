from __future__ import annotations

import importlib
import re
from typing import Optional

from apps._lib.interface import build_interface, join_lines
from apps._lib.output import truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "claim_extract"
_DEFAULT_MAX_CLAIMS = 12
_MAX_MAX_CLAIMS = 40
_DEFAULT_MIN_SENTENCE_CHARS = 40
_DEFAULT_MAX_SENTENCE_CHARS = 400
_MAX_MAX_SENTENCE_CHARS = 1000
_DEFAULT_MAX_CHARS = 20000
_MAX_MAX_CHARS = 60000
_INTERFACE_LINES = 40

_HEDGE_CUES = ("however", "but", "despite", "suggests", "may", "significant")
_BOILERPLATE = ("cookie", "subscribe", "sign up", "all rights reserved")
_CITATION_RE = re.compile(r"(\[\d+\]|\(\d{4}\)|et\s+al\.?)", re.I)
_NUMBER_RE = re.compile(
    r"\b\d+(?:[.,]\d+)?\s*(?:%|percent|kg|km|mi|m|s|h|days?|months?|years?|\$|usd)\b",
    re.I,
)
_SENT_SPLIT_RE = re.compile(r"[.!?\n]+")
_WORD_RE = re.compile(r"\b\w+\b")

# Per-agent canonical last result. The harness rebuilds the action dict on
# every execute, so stored tab params only reach generate_interface() — keep
# the last view here, keyed by agent_id, and echo it to _update_tabs so a human
# stepping in can observe the mined rows in the tab. No cross-agent state.
_RESULTS: dict[str, dict] = {}


def _result_key(agent_id) -> str:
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


def _norm(text: str) -> str:
    return " ".join(str(text).lower().split())


def _terms(text: str) -> list[str]:
    return [t for t in _WORD_RE.findall(str(text).lower()) if len(t) >= 2]


def _as_bool(value, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "0", "no", "off", "")
    return bool(value) if value is not None else default


def _read_tab_text(tab_ref: str, params: dict) -> str:
    """Best-effort read via the accepted apps/_lib/tabs.py helper, if landed.
    Never duck-types core internals; offline text path is the primary source."""
    if not tab_ref:
        return ""
    try:
        mod = importlib.import_module("apps._lib.tabs")
    except Exception:
        return ""
    for name in ("read_tab_text", "get_tab_text", "read_tab"):
        fn = getattr(mod, name, None)
        if not callable(fn):
            continue
        try:
            try:
                out = fn(tab_ref, agent_id=params.get("agent_id", ""))
            except TypeError:
                out = fn(tab_ref)
        except Exception:
            continue
        if isinstance(out, dict):
            out = out.get("text") or out.get("content") or ""
        if isinstance(out, str) and out.strip():
            return out
    return ""


def _score_sentence(text: str, position: int, query_terms: list[str], keywords: list[str]) -> tuple[int, str]:
    score = 0
    why: list[str] = []

    def add(tag: str, points: int) -> None:
        nonlocal score
        score += points
        if tag not in why:
            why.append(tag)

    low = text.lower()
    words = set(_WORD_RE.findall(low))
    for term in query_terms:
        if term in words:
            add("query", 2)
    for kw in keywords:
        if kw and kw in low:
            add("keyword", 2)
    if _NUMBER_RE.search(text):
        add("number", 2)
    if _CITATION_RE.search(text):
        add("citation", 2)
    if any(cue in low for cue in _HEDGE_CUES):
        add("hedge", 1)
    if position <= 3:
        add("early", 1)
    if any(bp in low for bp in _BOILERPLATE):
        add("boilerplate", -3)
    return score, "+".join(why) or "base"


def mine_claims(params: dict, config: Optional[dict] = None) -> dict:
    config = config if isinstance(config, dict) else {}
    source = _cap(params.get("source"), 200)
    query = _cap(params.get("query"), 200)

    text = params.get("text") or ""
    tab_ref = _cap(params.get("tab_ref"), 200)
    if not str(text).strip() and tab_ref:
        text = _read_tab_text(tab_ref, params)
    text = str(text or "")
    if not text.strip():
        return {
            "success": False,
            "claims": [],
            "claim_count": 0,
            "considered": 0,
            "truncated": False,
            "error": "no text to mine (pass 'text' or a resolvable 'tab_ref')",
            "source": source,
            "query": query,
        }

    max_chars = _coerce_int(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _MAX_MAX_CHARS,
    )
    min_chars = _coerce_int(
        config.get("min_sentence_chars", _DEFAULT_MIN_SENTENCE_CHARS),
        _DEFAULT_MIN_SENTENCE_CHARS, 10, 200,
    )
    max_sent = _coerce_int(
        params.get("max_sentence_chars", _DEFAULT_MAX_SENTENCE_CHARS),
        _DEFAULT_MAX_SENTENCE_CHARS, 1, _MAX_MAX_SENTENCE_CHARS,
    )
    max_claims = _coerce_int(
        params.get("max_claims", config.get("max_claims", _DEFAULT_MAX_CLAIMS)),
        _DEFAULT_MAX_CLAIMS, 1, _MAX_MAX_CLAIMS,
    )
    dedupe = _as_bool(params.get("dedupe"), default=True)

    clipped, chars_truncated, _total = truncate_text(text, max_chars=max_chars)
    query_terms = _terms(query)
    keywords = [k.strip().lower() for k in str(params.get("keywords") or "").split(",") if k.strip()]

    rows: list[dict] = []
    for position, part in enumerate(_SENT_SPLIT_RE.split(clipped), 1):
        sentence = _cap(part, max_sent)
        if len(sentence) < min_chars:
            continue
        score, why = _score_sentence(sentence, position, query_terms, keywords)
        rows.append({"text": sentence, "score": score, "why": why, "index": position})

    truncated = chars_truncated
    if dedupe:
        seen: dict[str, dict] = {}
        for row in rows:
            key = _norm(row["text"])
            prev = seen.get(key)
            if prev is None or row["score"] > prev["score"]:
                seen[key] = row
        rows = list(seen.values())

    considered = len(rows)
    rows.sort(key=lambda r: (-r["score"], r["index"]))
    if len(rows) > max_claims:
        rows = rows[:max_claims]
        truncated = True

    summary = (
        f"claim_extract: {source or '(no source)'} -> {len(rows)} claims from "
        f"{considered}{' (truncated)' if truncated else ''}"
    )
    return {
        "success": True,
        "claims": rows,
        "claim_count": len(rows),
        "considered": considered,
        "truncated": truncated,
        "source": source,
        "query": query,
        "past_action_summary": summary,
    }


def _cap_lines(lines: list[str], limit: int = _INTERFACE_LINES) -> list[str]:
    if len(lines) <= limit:
        return lines
    return lines[: limit - 1] + [f"  ... ({len(lines) - limit + 1} more lines omitted)"]


def generate_claim_extract_interface(
    params: dict, tab_label: Optional[str] = None
) -> str:
    claims = params.get("claims")
    claims = [c for c in claims if isinstance(c, dict)] if isinstance(claims, list) else []
    claim_count = _coerce_int(params.get("claim_count"), len(claims), 0, 10 ** 9)
    considered = _coerce_int(params.get("considered"), 0, 0, 10 ** 9)
    truncated = bool(params.get("truncated"))
    source = str(params.get("source") or "")
    query = str(params.get("query") or "")
    last_error = str(params.get("last_error") or "")

    result = None
    if claims or last_error or params.get("touched"):
        result = {
            "success": True,
            "claims": claims,
            "claim_count": claim_count,
            "considered": considered,
            "truncated": truncated,
            "error": last_error,
        }

    def success_lines(res: dict):
        lines: list[str] = []
        if res.get("error"):
            lines.append(f"  Error: {res['error']}")
        for row in res["claims"]:
            lines.append(
                f"  #{row.get('index', '?')} [{row.get('score', 0)}] "
                f"({row.get('why', '')}) {row.get('text', '')}"
            )
        return lines

    head = (
        f"  Source: {source or '(none)'}  Query: {query or '(none)'}"
        f"{'  [truncated]' if truncated else ''}"
    )
    rendered = build_interface(
        _APP_ID,
        tab_label,
        [head, f"  {claim_count} claims from {considered} considered"],
        result,
        success_lines,
        'Not executed yet. Run execute with {"text": "...", "query": "..."}.',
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


class ClaimExtractHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_claim_extract_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        config = _app_config_from(params, self)
        key = _result_key(agent_id)
        result = mine_claims(params, config=config)

        prior = _RESULTS.get(key, {})
        if result.get("success"):
            _RESULTS[key] = {
                "claims": result["claims"],
                "claim_count": result["claim_count"],
                "considered": result["considered"],
                "truncated": result["truncated"],
                "source": result["source"],
                "query": result["query"],
                "last_error": "",
                "touched": True,
            }
            view = dict(_RESULTS[key])
        else:
            view = dict(prior)
            view["last_error"] = result.get("error", "")

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "claims": view.get("claims", []),
                    "claim_count": view.get("claim_count", 0),
                    "considered": view.get("considered", 0),
                    "truncated": view.get("truncated", False),
                    "source": view.get("source", ""),
                    "query": view.get("query", ""),
                    "last_error": view.get("last_error", ""),
                    "touched": view.get("touched", False),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"claim_extract: {result.get('claim_count', 0)} claims"
            + (f" (error: {result['error']})" if result.get("error") else "")
        )
