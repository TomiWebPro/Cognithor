"""Offline, deterministic passage locator over cached documents, held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. The cache and
the last locate pass are echoed into this app's own tab via _update_tabs under
the same _tab_label so they survive the per-turn context rebuild (the
grounding_check/source_compare tab-authoritative cache pattern — issue #115;
the module-local _DOCS map is a fallback only). No filesystem, network or
shell I/O and no code execution: documents are pasted text only, URLs never
appear and are never fetched.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "evidence_passage"
_OPS = {"locate", "cache", "list_docs", "clear"}
_MODES = {"sentence", "window"}

_DEFAULT_MAX_DOCS = 10
_HARD_MAX_DOCS = 30
_DEFAULT_MAX_DOC_CHARS = 5000
_HARD_MAX_DOC_CHARS = 20000
_DEFAULT_MAX_ROWS = 12
_HARD_MAX_ROWS = 60
_DEFAULT_MAX_CHARS = 260
_HARD_MAX_CHARS = 1000
_DEFAULT_WINDOW_CHARS = 420
_MIN_WINDOW_CHARS = 80
_MAX_WINDOW_CHARS = 2000
_DEFAULT_MIN_SCORE = 0.15

_INPUT_DOCS_CAP = 200        # hard cap on JSON list length before slicing
_ID_CAP = 120
_CLAIM_CAP = 500
_NAME_CAP = 80
_MAX_SEGMENTS = 300          # bound sentences/windows per doc
_ROW_LINES = 12
_INTERFACE_LINES = 50

# Fixed English stopword set (deterministic; no language data files).
_STOPWORDS = frozenset("""
a an and are as at be been being but by can could did do does doing for from
had has have having he her here hers him his how i if in into is it its just
may me might more most much must my no not now of on or our out over own same
she should so than that the their them then there these they this those to
too under until up was we were what when where which who whom why will with
would you your
""".split())

_CUE_RE = re.compile(r"\b(because|therefore|shows?|indicates?|found|concluded|reports?|due)\b", re.I)
_NEG_RE = re.compile(r"\b(no|not|never|however|although|refutes?|contradicts?|declined?|fell)\b", re.I)
_WORD_RE = re.compile(r"\w+")
_PHRASE_RE = re.compile(r'"([^"]{1,120})"|\'([^\']{1,120})\'')
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")

# Fallback only; tab state (doc_state param) is authoritative.
_DOCS: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _cap_ex(value, max_chars: int):
    """Return (capped single-line text, was_truncated)."""
    if value is None:
        return "", False
    text = " ".join(str(value).split())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, tr


def _cap(value, max_chars: int) -> str:
    return _cap_ex(value, max_chars)[0]


def _parse_min_score(value) -> Optional[float]:
    """Return a min score in [0, 1], or None on bad/out-of-range input."""
    if value in (None, ""):
        return _DEFAULT_MIN_SCORE
    try:
        s = float(value)
    except (TypeError, ValueError):
        return None
    if s != s or s < 0.0 or s > 1.0:  # NaN guard + range
        return None
    return s


def _parse_docs(params: dict, max_docs: int, max_doc_chars: int):
    """Parse a JSON list of {doc_id, text}. Returns (docs, error, truncated)."""
    raw = params.get("docs_json")
    if raw in (None, ""):
        return None, "docs_json must be a JSON array of documents", False
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return None, "docs_json must be a valid JSON array", False
    if not isinstance(data, list):
        return None, "docs_json must be a JSON array", False
    if len(data) > _INPUT_DOCS_CAP:
        return None, f"docs_json has {len(data)} documents (max {_INPUT_DOCS_CAP})", False

    docs: dict[str, dict] = {}
    char_truncated = False
    for idx, item in enumerate(data):
        if not isinstance(item, dict):
            return None, f"document #{idx + 1} must be an object", False
        did = _cap(item.get("doc_id"), _ID_CAP)
        if not did:
            return None, f"document #{idx + 1} is missing doc_id", False
        body, was = _cap_ex(item.get("text"), max_doc_chars)
        char_truncated = char_truncated or was
        docs[did] = {"text": body}
    truncated = len(data) > max_docs or char_truncated
    return dict(list(docs.items())[:max_docs]), "", truncated


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "docs": {}, "docs_scanned": 0, "passages_scanned": 0,
        "found": False, "top_passage": "", "passages": [],
        "grounding_params": {}, "verdict_params": {}, "truncated": False,
    }


def _passages_from_text(text: str, mode: str, window_chars: int, max_chars: int):
    """Return ([(position, passage_text)], char_truncated), bounded by _MAX_SEGMENTS."""
    segments = []
    char_truncated = False
    if mode == "window":
        step = max(1, window_chars // 2)
        pos = 0
        while pos < len(text) and len(segments) < _MAX_SEGMENTS:
            chunk = text[pos:pos + window_chars].strip()
            if chunk:
                capped, was = _cap_ex(chunk, max_chars)
                segments.append((pos, capped))
                char_truncated = char_truncated or was
            pos += step
    else:
        cursor = 0
        for part in _SENT_SPLIT_RE.split(text):
            idx = text.find(part, cursor) if part else -1
            if part and part.strip():
                capped, was = _cap_ex(part.strip(), max_chars)
                segments.append((idx if idx >= 0 else cursor, capped))
                char_truncated = char_truncated or was
            if idx >= 0:
                cursor = idx + len(part)
            if len(segments) >= _MAX_SEGMENTS:
                break
    return segments, char_truncated


def _query_terms(claim: str):
    """Return (terms, phrases, numbers) folded for scoring."""
    terms = [t for t in _WORD_RE.findall(claim.lower()) if t and t not in _STOPWORDS]
    if not terms:
        terms = [t for t in _WORD_RE.findall(claim.lower()) if t]
    phrases = []
    for m in _PHRASE_RE.finditer(claim):
        phrase = " ".join((m.group(1) or m.group(2) or "").lower().split())
        if phrase and phrase not in phrases:
            phrases.append(phrase)
    numbers = _NUMBER_RE.findall(claim)
    return list(dict.fromkeys(terms)), phrases[:8], numbers[:8]


def _score_passage(claim_terms, phrases, numbers, passage: str):
    """Return (score, method, stance_hint) for one passage."""
    low = passage.lower()
    ptokens = set(_WORD_RE.findall(low))
    matched = [t for t in claim_terms if t in ptokens]
    coverage = len(matched) / len(claim_terms) if claim_terms else 0.0

    token_score = round(0.6 * coverage, 4)
    phrase_score = 0.4 if any(p in low for p in phrases) else 0.0
    number_score = 0.3 if any(n in passage for n in numbers) else 0.0
    cue_score = 0.25 if _CUE_RE.search(low) else 0.0

    negated = False
    for term in matched:
        for m in re.finditer(re.escape(term), low):
            window = low[max(0, m.start() - 60): min(len(low), m.end() + 60)]
            if _NEG_RE.search(window):
                negated = True
                break
        if negated:
            break

    raw = token_score + phrase_score + number_score + cue_score - (0.35 if negated else 0.0)
    score = round(max(0.0, min(1.0, raw)), 4)

    contributions = [
        ("token_overlap", token_score), ("phrase", phrase_score),
        ("number", number_score), ("cue", cue_score),
    ]
    method = max(contributions, key=lambda kv: (kv[1], -["token_overlap", "phrase", "number", "cue"].index(kv[0])))[0]
    if all(c[1] == 0 for c in contributions):
        method = "token_overlap"
    stance = "contradicts" if negated else "supports"
    return score, method, stance


def execute_evidence_passage(params: dict, config: dict, state: dict):
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}

    max_docs = _clamp_int(
        params.get("max_docs", config.get("max_docs", _DEFAULT_MAX_DOCS)),
        _DEFAULT_MAX_DOCS, 1, _HARD_MAX_DOCS,
    )
    max_doc_chars = _clamp_int(
        params.get("max_doc_chars", config.get("max_doc_chars", _DEFAULT_MAX_DOC_CHARS)),
        _DEFAULT_MAX_DOC_CHARS, 1, _HARD_MAX_DOC_CHARS,
    )
    max_rows = _clamp_int(
        params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
        _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS,
    )
    max_chars = _clamp_int(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    window_chars = _clamp_int(
        params.get("window_chars", config.get("window_chars", _DEFAULT_WINDOW_CHARS)),
        _DEFAULT_WINDOW_CHARS, _MIN_WINDOW_CHARS, _MAX_WINDOW_CHARS,
    )

    op = str(params.get("op") or "locate").strip().lower()
    mode = str(params.get("mode", config.get("mode", "sentence")) or "sentence").strip().lower()
    doc_id = _cap(params.get("doc_id"), _ID_CAP)
    truncated = False
    error = ""
    if op not in _OPS:
        error = f"Unknown op: {op}"
    if not error and mode not in _MODES:
        error = f"Invalid mode: {mode}"

    docs = {k: dict(v) for k, v in state.get("docs", {}).items()
            if isinstance(k, str) and isinstance(v, dict)}
    shown_docs = []
    result_rows = []
    found = False
    top_passage = ""
    grounding_params = {}
    verdict_params = {}
    docs_scanned = 0
    passages_scanned = 0

    if not error and op == "clear":
        if doc_id:
            if doc_id not in docs:
                error = f"unknown doc_id: {doc_id}"
            else:
                docs.pop(doc_id, None)
        else:
            docs = {}
        shown_docs = [{"doc_id": d, "chars": len(v.get("text", ""))} for d, v in docs.items()]

    elif not error and op == "list_docs":
        shown_docs = [{"doc_id": d, "chars": len(v.get("text", ""))}
                      for d, v in list(docs.items())[:max_docs]]
        truncated = len(docs) > max_docs

    elif not error and op == "cache":
        parsed, parse_err, parsed_tr = _parse_docs(params, max_docs, max_doc_chars)
        truncated = truncated or parsed_tr
        if parse_err:
            error = parse_err
        else:
            docs = parsed
            shown_docs = [{"doc_id": d, "chars": len(v.get("text", ""))} for d, v in docs.items()]

    elif not error and op == "locate":
        claim = _cap(params.get("claim"), _CLAIM_CAP)
        min_score = _parse_min_score(
            params.get("min_score", config.get("min_score", _DEFAULT_MIN_SCORE))
        )
        if not claim:
            error = "locate requires a non-empty 'claim'"
        elif min_score is None:
            error = "min_score must be a number between 0 and 1"

        source_docs = docs
        if not error and params.get("docs_json") not in (None, ""):
            parsed, parse_err, parsed_tr = _parse_docs(params, max_docs, max_doc_chars)
            truncated = truncated or parsed_tr
            if parse_err:
                error = parse_err
            else:
                source_docs = parsed  # inline, not cached
        if not error and doc_id:
            if doc_id not in source_docs:
                error = f"unknown doc_id: {doc_id}"
            else:
                source_docs = {doc_id: source_docs[doc_id]}

        if not error:
            claim_terms, phrases, numbers = _query_terms(claim)
            scored = []
            for did, rec in source_docs.items():
                body, was = _cap_ex(rec.get("text", ""), max_doc_chars)
                truncated = truncated or was
                passages, passage_tr = _passages_from_text(body, mode, window_chars, max_chars)
                truncated = truncated or passage_tr
                for position, passage in passages:
                    score, method, stance = _score_passage(claim_terms, phrases, numbers, passage)
                    scored.append({
                        "doc_id": did, "passage": passage, "score": score,
                        "method": method, "stance_hint": stance, "position": position,
                    })
            docs_scanned = len(source_docs)
            passages_scanned = len(scored)
            if len(scored) > _MAX_SEGMENTS * max_docs:
                truncated = True
            scored = [r for r in scored if r["score"] >= min_score]
            scored.sort(key=lambda r: (-r["score"], r["doc_id"], r["position"]))
            if len(scored) > max_rows:
                truncated = True
            result_rows = scored[:max_rows]
            found = bool(result_rows)
            top_passage = result_rows[0]["passage"] if found else ""

            if found:
                top = result_rows[0]
                # strict: the passage is an exact substring of the cached (and
                # whitespace-normalised) doc, so verbatim verification is the
                # right hand-off (token mode scores short quotes too low).
                grounding_params = {
                    "op": "check", "doc_id": top["doc_id"], "quote": top["passage"],
                    "mode": "strict", "quote_id": "p1",
                }
                evidence = []
                seen_docs = set()
                for r in result_rows:  # one passage per doc where possible
                    if r["doc_id"] in seen_docs and len(seen_docs) < len(result_rows):
                        continue
                    seen_docs.add(r["doc_id"])
                    evidence.append({
                        "text": r["passage"], "source": r["doc_id"],
                        "stance": r["stance_hint"], "confidence": r["score"],
                    })
                name = _cap(claim, _NAME_CAP) or "claim"
                verdict_params = {
                    "op": "set", "name": name, "claim": _cap(claim, _CLAIM_CAP),
                    "evidence": evidence,
                    # claim_verdict needs set-then-evaluate; carry both steps.
                    "then_evaluate": {"op": "evaluate", "name": name},
                }

    doc_ids = list(docs.keys())
    if error:
        summary = f"evidence_passage failed: {error}"
    elif op == "locate":
        summary = (
            f"evidence_passage: found={'yes' if found else 'no'} "
            f"top={result_rows[0]['score'] if found else 0} "
            f"docs={docs_scanned} passages={passages_scanned}"
        )
    else:
        summary = f"evidence_passage: {op} -> docs={len(docs)}"

    result = {
        "success": not error, "op": op,
        "docs_scanned": docs_scanned, "passages_scanned": passages_scanned,
        "found": found, "top_passage": top_passage, "passages": result_rows,
        "grounding_params": grounding_params, "verdict_params": verdict_params,
        "doc_ids": doc_ids, "truncated": bool(truncated),
        "past_action_summary": summary,
    }
    if error:
        result["error"] = error

    new_state = dict(state)
    new_state.update({
        "has_executed": True, "last_op": op, "last_error": error,
        "docs": docs, "docs_scanned": docs_scanned,
        "passages_scanned": passages_scanned, "found": found,
        "top_passage": top_passage, "passages": result_rows,
        "grounding_params": grounding_params, "verdict_params": verdict_params,
        "truncated": bool(truncated),
    })
    result["_state"] = new_state
    return result


def generate_evidence_passage_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = params.get("doc_state") if isinstance(params.get("doc_state"), dict) else {}
    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    passages = state.get("passages") if isinstance(state.get("passages"), list) else []
    grounding = state.get("grounding_params") if isinstance(state.get("grounding_params"), dict) else {}
    verdict = state.get("verdict_params") if isinstance(state.get("verdict_params"), dict) else {}
    docs = state.get("docs") if isinstance(state.get("docs"), dict) else {}
    found = bool(state.get("found"))
    top = state.get("top_passage") or ""
    docs_scanned = state.get("docs_scanned", 0)
    passages_scanned = state.get("passages_scanned", 0)
    truncated = bool(state.get("truncated"))
    top_score = passages[0].get("score", 0) if passages else 0

    result = None
    if has_executed:
        result = {
            "success": not last_error, "error": last_error, "passages": passages,
            "grounding_params": grounding, "verdict_params": verdict,
            "top_passage": top, "found": found,
        }

    request_lines = [
        f"  Docs: {len(docs)}  Scanned: {docs_scanned}/{passages_scanned}  "
        f"Found: {'yes' if found else 'no'}  Top: {top_score}",
    ]
    if truncated:
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(res: dict):
        lines = ["  Passages:"]
        for p in res["passages"][:_ROW_LINES]:
            lines.append(
                f"    - {p.get('doc_id', '')}: {p.get('passage', '')} "
                f"[{p.get('score', 0)}/{p.get('method', '')}/{p.get('stance_hint', '')}]"
            )
        if not res["passages"]:
            lines.append("    - (none above min_score)")
        if res.get("grounding_params"):
            gp = res["grounding_params"]
            lines.append(
                f"  Ground: check {gp.get('doc_id', '')} quote={_cap(gp.get('quote', ''), 120)}"
            )
        if res.get("verdict_params"):
            vp = res["verdict_params"]
            lines.append(
                f"  Verdict: {vp.get('name', '')} | evidence="
                f"{len(vp.get('evidence', []))} (set then evaluate)"
            )
        return lines

    rendered = build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines,
        'Not executed yet. Execute with {"claim":"X raised revenue",'
        '"docs_json":"[{\\"doc_id\\":\\"d1\\",'
        '\\"text\\":\\"Revenue rose 12% in Q3 because of new pricing.\\"}]"}.',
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
        if isinstance(params, dict) and isinstance(params.get("doc_state"), dict):
            return params["doc_state"]
    return {}


class EvidencePassageHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_evidence_passage_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("doc_state")
        if not isinstance(state, dict) or not state:
            state = _tab_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
        if not state:
            state = _DOCS.get(key, {})

        result = execute_evidence_passage(params, config=config, state=state)
        new_state = result.pop("_state", {})

        # Only adopt returned state when the op succeeded; errors leave the
        # authoritative tab state untouched (clean failure semantics).
        if result.get("success"):
            _DOCS[key] = dict(new_state)
        else:
            new_state = dict(state)
            new_state["has_executed"] = True
            new_state["last_error"] = result.get("error", "")

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "doc_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"evidence_passage: {result.get('op', 'locate')}"
        )
