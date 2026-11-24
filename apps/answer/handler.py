"""Staged cited-answer delivery chain held in tab state (one survivor app).

Folds answer_seed / answer_outline / answer_draft / answer_review into a
single app driven by a `stage` param over ONE shared registry (kills the
four-registry / four-paste-hop chain): seed maps verdict rows to numbered
sources S<n> + cited claims C<n>; outline structures sections with coverage
gaps; draft composes the answer with inline [n] citations; review is the
delivery gate — ONLY it can set ready=true. One claim->source validator
(drop/flag/gate severities) + one coverage scorer are shared. State echoes to
this app's own tab via _update_tabs under the same _tab_label (issue #115
tab-authoritative pattern; module _STATE is a fallback only). Offline,
stdlib json/urllib.parse only; no core edits.
"""
from __future__ import annotations

import json
import urllib.parse
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "answer"
_STAGES = ("seed", "outline", "draft", "review")
_VERDICTS = {"supported", "refuted", "uncertain"}

_DEFAULT_MAX_CLAIMS = 12
_DEFAULT_MAX_SOURCES = 12
_DEFAULT_MAX_CHARS = 600
_DEFAULT_MAX_CITATIONS = 4
_HARD_MAX_CLAIMS = 50
_HARD_MAX_SOURCES = 30
_HARD_MAX_CHARS = 2000
_MAX_SECTIONS = 12
_MAX_ISSUES = 20
_MAX_CITATIONS = 10
_NAME_CAP = 120
_ID_CAP = 80
_INTERFACE_LINES = 50
_OUTLINE_LINES = 40
_OUTLINE_CHARS = 3200
_DRAFT_CHARS = 2000
_FIX_CHARS = 800
_INPUT_CAP = 200

# Query keys dropped when canonicalizing a source URL.
_TRACKING_KEYS = frozenset({
    "fbclid", "gclid", "gbraid", "wbraid", "mc_cid", "mc_eid", "ref",
    "ref_src", "aff_id", "affiliate_id", "spm", "igshid",
})

_EMPTY_HINT = (
    'Not executed yet. Run execute with {"stage": "seed", "title": "...", '
    '"verdicts_json": "[{\\"claim\\":\\"...\\",\\"verdict\\":\\"supported\\",'
    '\\"citations\\":[{\\"source\\":\\"https://example.org/a\\"}]}]"}.'
)

# Fallback only; the open tab's answer_state (read back via ctx) is authoritative.
_STATE: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _cap_ex(value, max_chars: int):
    if value is None:
        return "", False
    out, tr, _total = truncate_text(" ".join(str(value).split()), max_chars=max_chars, marker="")
    return out, bool(tr)


def _cap(value, max_chars: int) -> str:
    return _cap_ex(value, max_chars)[0]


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


def _parse_bool(value, default: bool):
    if value is None or value == "":
        return default, True
    if isinstance(value, bool):
        return value, True
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True, True
        if s in ("0", "false", "no", "off"):
            return False, True
    return default, False


def _as_list(raw, label: str):
    """Coerce a JSON string / list to a list; returns (list_or_None, error)."""
    if raw is None or raw == "":
        return [], ""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return None, f"{label} must be a valid JSON array"
    if not isinstance(raw, list):
        return None, f"{label} must be a JSON array"
    return raw, ""


def _norm_id(value) -> str:
    return " ".join(str(value or "").casefold().split())


def _looks_url(value: str) -> bool:
    return "://" in value or value.lower().startswith("www.")


def _canon_url(raw: str) -> str:
    """Lowercased scheme/host/path, no www./fragment/tracking params.

    Divergent 'loose' variant (implicit http://, www. strip, lowercased+sorted
    pairs, no port normalization) — kept byte-identical; local stand-in until
    gate lands apps._lib.url.canonical_url (issue #151).
    """
    try:
        candidate = raw if "://" in raw else "http://" + raw
        parsed = urllib.parse.urlparse(candidate)
    except Exception:
        return " ".join(raw.lower().split())
    scheme = (parsed.scheme or "http").lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    path = (parsed.path or "").rstrip("/")
    try:
        pairs = [(k.lower(), v.lower()) for k, v in
                 urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
                 if not (k.lower() == "utm" or k.lower().startswith("utm_")
                         or k.lower() in _TRACKING_KEYS)]
        query = urllib.parse.urlencode(sorted(pairs))
    except Exception:
        query = ""
    return f"{scheme}://{host}{path}" + (f"?{query}" if query else "")


def _source_info(citation, max_chars: int):
    """Return (canonical_key, url_display, title_display); empty key = unresolved."""
    if not isinstance(citation, dict):
        citation = {"source": _cap(citation, max_chars)}
    url = _cap(citation.get("url"), max_chars)
    source = _cap(citation.get("source"), max_chars)
    title = _cap(citation.get("title"), max_chars)
    key_src = url or source or title or ""
    if not key_src:
        return "", "", ""
    if _looks_url(key_src):
        key = _canon_url(key_src)
        url_disp = url or (source if _looks_url(source) else "") or key_src
        title_disp = title or (source if not _looks_url(source) else "") or url_disp
    else:
        key = " ".join(key_src.lower().split())
        url_disp = url if _looks_url(url) else ""
        title_disp = title or (source if not _looks_url(source) else "") or url_disp
    return key, url_disp, title_disp


def _state_rows(state: dict, key: str) -> list[dict]:
    rows = state.get(key) if isinstance(state.get(key), list) else []
    return [dict(r) for r in rows if isinstance(r, dict)]


def _state_strs(state: dict, key: str) -> list[str]:
    rows = state.get(key) if isinstance(state.get(key), list) else []
    return [str(r) for r in rows if isinstance(r, str)]


def _normalize_verdicts(raw, max_chars: int):
    """Return (rows, error, char_truncated) from a JSON list of verdict rows."""
    data, err = _as_list(raw, "verdicts_json")
    if err:
        return None, err, False
    if len(data) > _INPUT_CAP:
        return None, f"verdicts_json has {len(data)} rows (max {_INPUT_CAP})", False
    rows = []
    char_tr = False
    for item in data:
        if not isinstance(item, dict):
            return None, "each verdict must be an object", False
        claim, c1 = _cap_ex(item.get("claim") or item.get("text"), max_chars)
        name, c2 = _cap_ex(item.get("name") or item.get("id"), _NAME_CAP)
        if not claim:
            return None, "each verdict needs a non-empty claim or text", False
        verdict = str(item.get("verdict") or "").strip().lower()
        char_tr = char_tr or c1 or c2
        cites = []
        for c in (item.get("citations") or [])[:_MAX_CITATIONS]:
            if isinstance(c, dict):
                src, s1 = _cap_ex(c.get("source"), max_chars)
                url, s2 = _cap_ex(c.get("url"), max_chars)
                ttl, s3 = _cap_ex(c.get("title"), max_chars)
                char_tr = char_tr or s1 or s2 or s3
                cites.append({"source": src, "url": url, "title": ttl})
            else:
                val, s5 = _cap_ex(c, max_chars)
                char_tr = char_tr or s5
                cites.append({"source": val, "url": "", "title": ""})
        rows.append({"name": name, "claim": claim, "verdict": verdict, "citations": cites})
    return rows, "", bool(char_tr)


def _seed_from_verdicts(rows: list[dict], max_claims: int, max_sources: int,
                        max_citations: int, max_chars: int) -> dict:
    """Build numbered sources + cited claims from verdict rows (seed stage)."""
    sources: list[dict] = []
    by_key: dict[str, str] = {}
    claims: list[dict] = []
    dropped: list[dict] = []
    unresolved: list[str] = []
    truncated = False

    def ensure_source(citation) -> Optional[str]:
        nonlocal truncated
        key, url, ttl = _source_info(citation, max_chars)
        if not key:
            raw = citation.get("source") or citation.get("url") or citation.get("title") or "" \
                if isinstance(citation, dict) else ""
            unresolved.append(_cap(raw or "(empty)", max_chars))
            return None
        if key in by_key:
            return by_key[key]
        if len(sources) >= max_sources:
            truncated = True
            return None
        sid = f"S{len(sources) + 1}"
        sources.append({"id": sid, "url": url, "title": ttl or url or sid})
        by_key[key] = sid
        return sid

    for row in rows[:max_claims]:
        verdict = row.get("verdict", "")
        if verdict not in _VERDICTS:
            dropped.append({"name": row.get("name", ""), "reason": "unknown_verdict"})
            continue
        if verdict != "supported":
            dropped.append({"name": row.get("name", ""), "reason": verdict})
            continue
        cites = row.get("citations") if isinstance(row.get("citations"), list) else []
        if len(cites) > max_citations:
            truncated = True
        sids: list[str] = []
        for cite in cites[:max_citations]:
            sid = ensure_source(cite)
            if sid and sid not in sids:
                sids.append(sid)
        if not sids:
            dropped.append({"name": row.get("name", ""), "reason": "no_citation"})
            continue
        claims.append({"id": f"C{len(claims) + 1}", "text": row.get("claim", ""), "source_ids": sids})

    return {
        "sources": sources, "claims": claims, "dropped": dropped,
        "unresolved": unresolved, "included_count": len(claims),
        "source_count": len(sources),
        "coverage": f"cited={len(claims)} total={len(rows)}",
        "truncated": bool(truncated or len(rows) > max_claims),
    }


def _normalize_sections(raw, max_chars: int):
    """Return (rows, error, char_truncated) from a list of section objects."""
    data, err = _as_list(raw, "sections_json")
    if err:
        return None, err, False
    if len(data) > _INPUT_CAP:
        return None, f"sections_json has {len(data)} rows (max {_INPUT_CAP})", False
    rows: list[dict] = []
    seen: set[str] = set()
    char_tr = False
    for item in data:
        if not isinstance(item, dict):
            return None, "each section must be an object", False
        sid, s1 = _cap_ex(item.get("id"), _ID_CAP)
        title, s2 = _cap_ex(item.get("title"), max_chars)
        question, s3 = _cap_ex(item.get("question"), max_chars)
        char_tr = char_tr or s1 or s2 or s3
        if not sid:
            return None, "each section needs a non-empty id", False
        if not title:
            return None, "each section needs a non-empty title", False
        if sid in seen:
            return None, f"duplicate section id: {sid}", False
        seen.add(sid)
        cids = []
        raw_cids = item.get("claim_ids")
        if isinstance(raw_cids, list):
            for c in raw_cids[:_MAX_SECTIONS]:
                cid, c1 = _cap_ex(c, _ID_CAP)
                char_tr = char_tr or c1
                if cid and cid not in cids:
                    cids.append(cid)
        rows.append({"id": sid, "title": title, "question": question, "claim_ids": cids})
        if len(rows) >= _MAX_SECTIONS:
            break
    return rows, "", bool(char_tr or len(data) > len(rows))


def _normalize_claims(raw, max_claims: int, max_chars: int):
    """Return (rows, error, char_truncated) from a list of claim objects."""
    data, err = _as_list(raw, "claims_json")
    if err:
        return None, err, False
    if len(data) > _INPUT_CAP:
        return None, f"claims_json has {len(data)} rows (max {_INPUT_CAP})", False
    rows: list[dict] = []
    seen: set[str] = set()
    char_tr = False
    for item in data:
        if not isinstance(item, dict):
            return None, "each claim must be an object", False
        text, c1 = _cap_ex(item.get("text") or item.get("claim"), max_chars)
        char_tr = char_tr or c1
        if not text:
            return None, "each claim needs non-empty text", False
        cid = _cap(item.get("id") or f"C{len(rows) + 1}", _ID_CAP)
        if cid in seen:
            return None, f"duplicate claim id: {cid}", False
        seen.add(cid)
        sids = []
        raw_sids = item.get("source_ids")
        if isinstance(raw_sids, list):
            for s in raw_sids[:_MAX_CITATIONS]:
                sid, c2 = _cap_ex(s, _ID_CAP)
                char_tr = char_tr or c2
                if sid and sid not in sids:
                    sids.append(sid)
        rows.append({"id": cid, "text": text, "source_ids": sids})
        if len(rows) >= max_claims:
            break
    return rows, "", bool(char_tr or len(data) > len(rows))


def _render_outline(title: str, sections: list[dict], claims: list[dict], max_chars: int) -> dict:
    """Compute section rows, gaps, coverage and a capped outline."""
    claim_by_id = {c.get("id", ""): c for c in claims}
    section_rows: list[dict] = []
    assigned: dict[str, str] = {}
    for s in sections[:_MAX_SECTIONS]:
        cids = []
        for raw in (s.get("claim_ids") if isinstance(s.get("claim_ids"), list) else []):
            cid = _cap(raw, _ID_CAP)
            if cid and cid in claim_by_id and cid not in cids:
                cids.append(cid)
        for cid in cids:
            assigned[cid] = s.get("id", "")
        citation_count = sum(1 for cid in cids for sid in (claim_by_id[cid].get("source_ids") or []) if sid)
        section_rows.append({
            "id": s.get("id", ""), "title": s.get("title", ""),
            "question": s.get("question", ""), "claim_ids": cids,
            "citation_count": citation_count,
        })

    filled = sum(1 for r in section_rows if r["claim_ids"])
    coverage = round(100 * filled / len(section_rows)) if section_rows else 0
    gaps = [{"kind": "empty_section", "id": r["id"], "reason": "no claims assigned"}
            for r in section_rows if not r["claim_ids"]]
    gaps += [{"kind": "unassigned_claim", "id": c.get("id", ""), "reason": "not placed in any section"}
             for c in claims if c.get("id", "") not in assigned]

    lines = [f"Title: {_cap(title, max_chars) or '(none)'}", ""]
    for i, r in enumerate(section_rows, 1):
        lines.append(f"{i}. {r['title']} ({r['id']})  claims={len(r['claim_ids'])} cites={r['citation_count']}")
        if r["question"]:
            lines.append(f"   Q: {r['question']}")
        for cid in r["claim_ids"]:
            lines.append(f"   - {cid}: {_cap(claim_by_id[cid].get('text', ''), max_chars)}")
    if gaps:
        lines += ["", f"Gaps: {len(gaps)}"] + [f"   {g['kind']}: {g['id']} ({g['reason']})" for g in gaps[:12]]
    outline, otr, _ol, _oc = truncate_lines("\n".join(lines), max_lines=_OUTLINE_LINES, max_chars=_OUTLINE_CHARS)
    return {
        "sections": section_rows, "gaps": gaps, "coverage_pct": coverage,
        "assigned_count": len(assigned), "outline": outline, "truncated": bool(otr),
    }


def _render_draft(title: str, sources: list[dict], claims: list[dict], max_chars: int):
    """Build the cited answer text + 1-based indexes of unsupported claims."""
    id_to_num = {}
    source_lines = []
    for idx, source in enumerate(sources, 1):
        id_to_num[_norm_id(source["id"])] = idx
        line = f"[{idx}] {source['title']}" + (f" — {source['url']}" if source.get("url") else "")
        source_lines.append(line)
    claim_lines = []
    unsupported = []
    for idx, claim in enumerate(claims, 1):
        nums = []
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
    lines = ([title] if title else []) + ["Answer:"] + (claim_lines or ["(no claims yet)"]) \
        + ["Sources:"] + (source_lines or ["(none)"])
    draft, truncated, _tl, _tc = truncate_lines("\n".join(lines), max_lines=1000, max_chars=max_chars)
    return draft, unsupported, truncated


def _match_verdict(claim_text: str, verdicts: list[dict]) -> Optional[dict]:
    key = _norm_id(claim_text)
    for v in verdicts:
        vkey = _norm_id(v.get("text") or v.get("claim") or v.get("name"))
        if vkey and vkey in key:
            return v
    return None


def _review(claims: list[dict], verdicts: list[dict], sources: list[dict],
            goals: list[str], allow_uncertain: bool,
            max_issues: int, max_chars: int) -> dict:
    """Gate the registry: issues + ready. Only this stage can release."""
    issues: list[dict] = []
    generated = 0
    n_sources = len(sources)

    def add(claim_index: int, severity: str, code: str, detail: str):
        nonlocal generated
        generated += 1
        if len(issues) < max_issues:
            detail_text, _tr, _n = truncate_text(detail, max_chars=max_chars, marker="")
            issues.append({"claim_index": claim_index, "severity": severity,
                           "code": code, "detail": " ".join(str(detail_text).split())})

    cited_claims = 0
    dangling_total = 0
    cited_source_nums: set[int] = set()
    for idx, claim in enumerate(claims, 1):
        text = claim["text"]
        nums = []
        dangling: list[str] = []
        for sid in claim.get("source_ids", []):
            num = next((i + 1 for i, s in enumerate(sources) if _norm_id(s.get("id")) == _norm_id(sid)), None)
            if num is None:
                dangling.append(str(sid))
            elif num not in nums:
                nums.append(num)
        dangling_total += len(dangling)
        if dangling:
            add(idx, "error", "dangling_citation",
                f"claim {idx} cites unknown source id(s) {','.join(dangling)}")
        if not nums:
            add(idx, "error", "uncited", f"claim {idx} has no citations: {text}")
        else:
            cited_claims += 1
            cited_source_nums.update(nums)
        verdict = _match_verdict(text, verdicts)
        if verdict and verdict["verdict"] in ("refuted", "uncertain"):
            if verdict["verdict"] == "refuted":
                add(idx, "error", "verdict_conflict",
                    f"claim {idx} presented as fact but refuted: {text}")
            elif allow_uncertain:
                add(idx, "warning", "verdict_conflict",
                    f"claim {idx} presented as fact but uncertain: {text}")
            else:
                add(idx, "error", "verdict_conflict",
                    f"claim {idx} presented as fact but uncertain: {text}")

    if sources:
        for sidx in range(1, n_sources + 1):
            if sidx not in cited_source_nums:
                add(sidx, "warning", "unused_source", f"source {sidx} is never cited")

    all_text = _norm_id(" ".join(c["text"] for c in claims))
    uncovered = [g for g in goals if g and _norm_id(g) not in all_text]
    for goal in uncovered:
        add(0, "warning", "uncovered_goal", f"planning goal not covered: {goal}")

    return {
        "ready": not any(i["severity"] == "error" for i in issues),
        "issues": issues, "issue_count": len(issues), "generated_count": generated,
        "claim_count": len(claims), "cited_count": cited_claims,
        "dangling_citations": dangling_total, "uncovered_goals": uncovered[:max_issues],
    }


def _fix_sketch(claims: list[dict], verdicts: list[dict], sources: list[dict],
                allow_uncertain: bool) -> str:
    """JSON {claims, sources} sketch with refuted/uncertain claims dropped."""
    if not verdicts:
        return ""
    kept = []
    for claim in claims:
        verdict = _match_verdict(claim["text"], verdicts)
        if (verdict and verdict["verdict"] == "refuted") or \
           (verdict and verdict["verdict"] == "uncertain" and not allow_uncertain):
            continue
        kept.append(claim)
    out, _tr, _n = truncate_text(json.dumps({"claims": kept, "sources": sources}, ensure_ascii=False),
                                 max_chars=_FIX_CHARS, marker="")
    return out


def _result_base(stage: str, title: str, state: dict, extra: dict) -> dict:
    base = {
        "success": True, "stage": stage, "title": title,
        "ready": state.get("ready", False),
        "sources": state.get("sources", []), "claims": state.get("claims", []),
        "sections": state.get("sections", []), "goals": state.get("goals", []),
        "draft": state.get("draft", ""), "outline": state.get("outline", ""),
        "gaps": state.get("gaps", []), "coverage_pct": state.get("coverage_pct", 0),
        "section_count": state.get("section_count", 0),
        "issue_count": state.get("issue_count", 0), "issues": state.get("issues", []),
        "uncovered": state.get("uncovered", []), "fix": state.get("fix", ""),
        "unsupported": state.get("unsupported", []),
        "truncated": bool(state.get("truncated")),
        "coverage": state.get("coverage", ""),
        "included_count": state.get("included_count", 0),
        "source_count": state.get("source_count", 0),
        "dropped": state.get("dropped", []), "unresolved": state.get("unresolved", []),
    }
    base.update(extra)
    return base


def execute_answer(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}

    stage = str(params.get("stage") or "seed").strip().lower()
    max_claims, ok1 = _parse_cap(params.get("max_claims", config.get("max_claims", _DEFAULT_MAX_CLAIMS)),
                                 _DEFAULT_MAX_CLAIMS, 1, _HARD_MAX_CLAIMS)
    max_sources, ok2 = _parse_cap(params.get("max_sources", config.get("max_sources", _DEFAULT_MAX_SOURCES)),
                                  _DEFAULT_MAX_SOURCES, 1, _HARD_MAX_SOURCES)
    max_chars, ok3 = _parse_cap(params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
                                _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    allow_uncertain, ok4 = _parse_bool(
        params.get("allow_uncertain", config.get("allow_uncertain", False)), False)
    error = ""
    if stage not in _STAGES:
        error = f"Unknown stage: {stage} (want {', '.join(_STAGES)})"
    elif not (ok1 and ok2 and ok3):
        error = "max_claims/max_sources/max_chars must be integers in range"
    elif not ok4:
        error = "allow_uncertain must be a boolean"

    title = _cap(params.get("title") if "title" in params else state.get("title", ""),
                 _DEFAULT_MAX_CHARS if error else max_chars)

    def failed(err: str, work: dict) -> dict:
        work.update({"has_executed": True, "last_stage": stage, "last_error": err,
                     "title": title, "truncated": bool(work.get("truncated")), "ready": False})
        return {
            "success": False, "stage": stage, "title": title, "error": err,
            "ready": False, "draft": "", "outline": "", "issues": [],
            "fix": "", "unsupported": [], "uncovered": [], "truncated": False,
            "past_action_summary": f"answer {stage} failed: {err}",
            "_state": work,
        }

    if error:
        return failed(error, dict(state))

    # ---- seed: verdict rows -> numbered sources + cited claims ----
    if stage == "seed":
        raw = params.get("verdicts_json")
        rows, perr, ptr = _normalize_verdicts(
            raw if raw not in (None, "") else state.get("verdicts", []), max_chars)
        if perr:
            return failed(perr, dict(state))
        seed = _seed_from_verdicts(rows, max_claims, max_sources, _DEFAULT_MAX_CITATIONS, max_chars)
        work = dict(state)
        work.update({
            "title": title, "verdicts": rows, "sources": seed["sources"],
            "claims": seed["claims"], "included_count": seed["included_count"],
            "source_count": seed["source_count"], "coverage": seed["coverage"],
            "dropped": seed["dropped"], "unresolved": seed["unresolved"],
            "ready": False,  # gate: only review releases
            "truncated": bool(ptr or seed["truncated"]), "last_stage": "seed",
            "last_error": "", "has_executed": True,
        })
        return _result_base("seed", title, work, {
            "past_action_summary": (
                f"answer seed: claims={seed['included_count']} "
                f"sources={seed['source_count']} dropped={len(seed['dropped'])}"
            ),
            "_state": work,
        })

    # ---- outline: sections + claim assignment -> coverage gaps ----
    if stage == "outline":
        sections, serr, st1 = _normalize_sections(params.get("sections_json"), max_chars)
        if serr:
            return failed(serr, dict(state))
        claims = _state_rows(state, "claims")
        ct1 = False
        if params.get("claims_json") not in (None, ""):
            claims, cerr, ct1 = _normalize_claims(params.get("claims_json"), max_claims, max_chars)
            if cerr:
                return failed(cerr, dict(state))
        view = _render_outline(title, sections, claims, max_chars)
        work = dict(state)
        work.update({
            "title": title, "sections": sections, "claims": claims,
            "sections_out": view["sections"], "gaps": view["gaps"],
            "coverage_pct": view["coverage_pct"], "outline": view["outline"],
            "assigned_count": view["assigned_count"], "section_count": len(sections),
            "ready": False,  # gate: only review releases
            "truncated": bool(st1 or ct1 or view["truncated"]),
            "last_stage": "outline", "last_error": "", "has_executed": True,
        })
        return _result_base("outline", title, work, {
            "past_action_summary": (
                f"answer outline: sections={len(sections)} "
                f"coverage={view['coverage_pct']}% gaps={len(view['gaps'])}"
            ),
            "_state": work,
        })

    # ---- draft: registry -> composed answer with inline [n] ----
    if stage == "draft":
        sources = _state_rows(state, "sources")
        if params.get("sources_json") not in (None, ""):
            raw_s, serr = _as_list(params.get("sources_json"), "sources_json")
            if serr:
                return failed(serr, dict(state))
            sources = [dict(s) for s in raw_s if isinstance(s, dict)][:max_sources]
        claims = _state_rows(state, "claims")
        if params.get("claims_json") not in (None, ""):
            claims, cerr, _ct = _normalize_claims(params.get("claims_json"), max_claims, max_chars)
            if cerr:
                return failed(cerr, dict(state))
        if not claims:
            return failed("nothing to draft: run stage=seed first or pass claims_json", dict(state))
        draft, unsupported, dtr = _render_draft(title, sources, claims, _DRAFT_CHARS)
        work = dict(state)
        work.update({
            "title": title, "sources": sources, "claims": claims,
            "draft": draft, "unsupported": unsupported,
            "ready": False,  # gate: only review releases
            "truncated": bool(work.get("truncated") or dtr),
            "last_stage": "draft", "last_error": "", "has_executed": True,
        })
        return _result_base("draft", title, work, {
            "past_action_summary": (
                f"answer draft: claims={len(claims)} sources={len(sources)} "
                f"unsupported={len(unsupported)}"
            ),
            "_state": work,
        })

    # ---- review: delivery gate (the ONLY stage that can release) ----
    claims = _state_rows(state, "claims")
    if params.get("claims_json") not in (None, ""):
        claims, cerr, _ct = _normalize_claims(params.get("claims_json"), max_claims, max_chars)
        if cerr:
            return failed(cerr, dict(state))
    if not claims:
        return failed("nothing to review: run stage=seed first or pass claims_json", dict(state))
    verdicts = _state_rows(state, "verdicts")
    sources = _state_rows(state, "sources")
    goals = _state_strs(state, "goals")
    if params.get("goals_json") not in (None, ""):
        gdata, gerr = _as_list(params.get("goals_json"), "goals_json")
        if gerr:
            return failed(gerr, dict(state))
        goals = [_cap(g, max_chars) for g in gdata if str(g).strip()]
    rv = _review(claims, verdicts, sources, goals, allow_uncertain, _MAX_ISSUES, max_chars)
    fix = _fix_sketch(claims, verdicts, sources, allow_uncertain)
    draft, _un, _dt = _render_draft(title, sources, claims, _DRAFT_CHARS)
    work = dict(state)
    work.update({
        "title": title, "claims": claims, "sources": sources,
        "goals": goals, "draft": draft, "issues": rv["issues"],
        "issue_count": rv["issue_count"], "uncovered": rv["uncovered_goals"],
        "fix": fix, "ready": bool(rv["ready"]),  # THE gate: only review releases
        "truncated": bool(work.get("truncated") or rv["generated_count"] > _MAX_ISSUES),
        "last_stage": "review", "last_error": "", "has_executed": True,
        "summary": f"ready={rv['ready']} claims={rv['claim_count']} "
                   f"cited={rv['cited_count']} issues={rv['issue_count']} "
                   f"dangling={rv['dangling_citations']}",
    })
    return _result_base("review", title, work, {
        "summary": work.get("summary", ""), "fix": fix,
        "claim_count": rv["claim_count"], "cited_count": rv["cited_count"],
        "dangling_citations": rv["dangling_citations"],
        "past_action_summary": (
            f"answer review: ready={'yes' if rv['ready'] else 'no'} "
            f"claims={rv['claim_count']} issues={rv['issue_count']}"
        ),
        "_state": work,
    })


def generate_answer_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state_raw = params.get("answer_state")
    state: dict = {}
    if isinstance(state_raw, dict):
        state = state_raw
    elif isinstance(state_raw, str) and state_raw.strip():
        try:
            loaded = json.loads(state_raw)
            if isinstance(loaded, dict):
                state = loaded
        except (ValueError, TypeError):
            state = {}

    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    last_stage = state.get("last_stage") or "seed"
    ready = bool(state.get("ready"))

    result = None
    if has_executed:
        result = {
            "success": not last_error, "error": last_error, "stage": last_stage,
            "ready": ready, "outline": state.get("outline", ""),
            "draft": state.get("draft", ""), "issues": state.get("issues", []),
            "fix": state.get("fix", ""), "unsupported": state.get("unsupported", []),
            "sources": state.get("sources", []), "claims": state.get("claims", []),
            "dropped": state.get("dropped", []), "unresolved": state.get("unresolved", []),
            "gaps": state.get("gaps", []), "coverage_pct": state.get("coverage_pct", 0),
        }

    request_lines = [
        f"  Stage: {last_stage}  Ready: {'yes' if ready else 'no'}  "
        f"Title: {_cap(state.get('title', ''), 120)}",
    ]
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(res: dict):
        lines: list[str] = []
        if res.get("error"):
            lines.append(f"  Error: {res['error']}")
        if last_stage == "seed":
            for s in (res.get("sources") or [])[:10]:
                if isinstance(s, dict):
                    lines.append(f"  {s.get('id', '?')} {_cap(s.get('url') or s.get('title') or '', 120)}")
            for c in (res.get("claims") or [])[:12]:
                if isinstance(c, dict):
                    sids = c.get("source_ids") if isinstance(c.get("source_ids"), list) else []
                    lines.append(f"  {c.get('id', '?')} {_cap(c.get('text', ''), 120)} -> {','.join(str(x) for x in sids)}")
            for d in (res.get("dropped") or [])[:6]:
                if isinstance(d, dict):
                    lines.append(f"  Dropped: {_cap(d.get('name', ''), 60)} ({d.get('reason', '?')})")
            if res.get("unresolved"):
                lines.append(f"  Unresolved: {len(res['unresolved'])} citation ref(s)")
        elif last_stage == "outline":
            outline = str(res.get("outline") or "")
            if outline:
                lines.extend("  " + ln for ln in outline.splitlines())
            lines.append(f"  Coverage: {res.get('coverage_pct', 0)}%  Gaps: {len(res.get('gaps', []))}")
        elif last_stage == "draft":
            for line in str(res.get("draft") or "").splitlines()[:_INTERFACE_LINES - 6]:
                lines.append(f"  {line}" if line else "")
            lines.append(f"  unsupported: {res.get('unsupported')}")
        else:  # review
            for issue in (res.get("issues") or [])[:14]:
                lines.append(
                    f"  claim[{issue.get('claim_index', 0)}] {issue.get('severity', '')} "
                    f"{issue.get('code', '')}: {issue.get('detail', '')}"
                )
            if res.get("fix"):
                lines.append("  Fix: " + _cap(res["fix"], 200))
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
            p = json.loads(raw) if raw else {}
        except Exception:
            continue
        if app_id != _APP_ID:
            continue
        if tab_label and label and label != tab_label:
            continue
        if isinstance(p, dict) and isinstance(p.get("answer_state"), dict):
            return p["answer_state"]
    return {}


class AnswerHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_answer_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("answer_state")
        if isinstance(state, str) and state.strip():
            try:
                loaded = json.loads(state)
                state = loaded if isinstance(loaded, dict) else None
            except (ValueError, TypeError):
                state = None
        if not isinstance(state, dict) or not state:
            state = _tab_state(
                getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""),
            )
        # Tab state is authoritative (issue #115). The module _STATE map is only
        # a fallback for tab-less calls: with a real tab open, a tab that never
        # echoed answer_state must read as EMPTY, not inherit another tab's
        # registry via the agent-scoped _STATE key.
        if not state and not tab_label:
            state = _STATE.get(key, {})

        result = execute_answer(params, config=config, state=state)
        new_state = result.pop("_state", {})
        _STATE[key] = dict(new_state)

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "answer_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"answer: {result.get('stage', 'seed')}"
        )