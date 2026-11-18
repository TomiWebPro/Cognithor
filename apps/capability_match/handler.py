"""Deterministic, read-only goal-to-app shortlist for composing apps.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
Paste a catalog of {app_id, name?, description?, dept?} descriptors once (or
read the one held in this app's own tab via the injected context), give a goal,
and score every app by weighted token overlap. Emits a capped ranked match
list, a selected shortlist, a dept-phased step skeleton, uncovered goal gaps
and ready-to-paste recipe_book / plan_validate params. The catalog lives in an
explicit `catalog_state` param echoed to this tab via _update_tabs — the tab is
the single source of truth (issue #115), so no process-global dict is used.
No I/O, no execution, no mutation of another tab.
"""
from __future__ import annotations

import json
import math
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_APPS = 100
_HARD_MAX_APPS = 200
_DEFAULT_MAX_MATCHES = 12
_HARD_MAX_MATCHES = 40
_DEFAULT_MAX_STEPS = 10
_HARD_MAX_STEPS = 30
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_CHARS = 1000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_DEFAULT_MIN_SCORE = 0.5
_INTERFACE_LINES = 50
_VALID_OPS = ("set_catalog", "match", "add_app", "list", "clear")
_DEPT_PHASE = {"net": 0, "media": 1, "dev": 2, "mem": 3, "fs": 4}
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "into", "have", "has",
    "our", "your", "you", "are", "was", "were", "will", "can", "should", "use",
    "using", "get", "set", "make", "all", "any", "not", "but", "its", "how",
    "what", "which", "when", "where", "then", "than", "each", "per", "via",
    "out", "up", "down", "more", "most", "some", "such", "also", "just",
})
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_CAMEL = re.compile(r"([a-z0-9])([A-Z])")
_DASH = re.compile(r"\s+[—–-]\s+")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clamp_float(value, default: float, lo: float, hi: float) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        n = default
    if math.isnan(n) or math.isinf(n):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, max_chars: int = 200) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text.strip()


def _json_line(obj, max_chars: int) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text


def _tokens(text, stopwords: bool) -> list[str]:
    lowered = str(text or "").lower()
    lowered = _CAMEL.sub(r"\1 \2", lowered)
    out = []
    for tok in _NON_ALNUM.split(lowered):
        if len(tok) >= 3 and (not stopwords or tok not in _STOPWORDS):
            if tok not in out:
                out.append(tok)
    return out


def _app_tokens(desc: dict, stopwords: bool) -> set[str]:
    toks: set[str] = set()
    toks.update(_tokens(desc.get("app_id", ""), False))
    toks.update(_tokens(desc.get("name", ""), stopwords))
    toks.update(_tokens(desc.get("description", ""), stopwords))
    return toks


def _parse_obj(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return dict(parsed) if isinstance(parsed, dict) else None
    return {}


def _parse_descriptors(raw, max_apps: int, max_chars: int, stopwords: bool):
    """Return (descriptors, ok, truncated). Each descriptor is a clean dict."""
    if isinstance(raw, str):
        if not raw.strip():
            return [], True, False
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return [], False, False
    if not isinstance(raw, (list, tuple)):
        return [], False, False
    truncated = len(raw) > max_apps
    out = []
    for item in raw[:max_apps]:
        if not isinstance(item, dict):
            return [], False, truncated
        app_id = _clean_str(item.get("app_id"), 64)
        if not app_id:
            return [], False, truncated
        desc = {
            "app_id": app_id,
            "name": _clean_str(item.get("name"), max_chars),
            "description": _clean_str(item.get("description"), max_chars),
            "dept": _clean_str(item.get("dept"), 32).lower(),
        }
        desc["tokens"] = sorted(_app_tokens(desc, stopwords))
        out.append(desc)
    return out, True, truncated


def _parse_apps_text(text: str, max_apps: int, max_chars: int, stopwords: bool):
    if not text or not str(text).strip():
        return [], True, False
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").splitlines()
    raw = []
    for line in lines[:max_apps]:
        parts = _DASH.split(line.strip(), maxsplit=1)
        app_id = _clean_str(parts[0], 64)
        if not app_id:
            continue
        description = _clean_str(parts[1], max_chars) if len(parts) > 1 else ""
        raw.append({"app_id": app_id, "description": description})
    return _parse_descriptors(raw, max_apps, max_chars, stopwords)


def _parse_boost(raw):
    parsed = _parse_obj(raw)
    if parsed is None:
        return None
    boost = {}
    for key, value in parsed.items():
        term = _clean_str(key, 32).lower()
        if not term:
            continue
        try:
            weight = float(value)
        except (TypeError, ValueError):
            return None
        if math.isnan(weight) or math.isinf(weight) or weight < 0:
            return None
        boost[term] = round(min(weight, 10.0), 3)
    return boost


def _seed_catalog(value) -> list[dict]:
    """Parse a catalog_state seed (JSON string/dict) into clean descriptors."""
    if isinstance(value, str):
        if not value.strip():
            return []
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return []
    if isinstance(value, dict):
        value = value.get("catalog", [])
    if not isinstance(value, list):
        return []
    out = []
    for item in value[:_HARD_MAX_APPS]:
        if not isinstance(item, dict):
            continue
        app_id = _clean_str(item.get("app_id"), 64)
        if not app_id:
            continue
        desc = {
            "app_id": app_id,
            "name": _clean_str(item.get("name"), 200),
            "description": _clean_str(item.get("description"), 200),
            "dept": _clean_str(item.get("dept"), 32).lower(),
            "tokens": item.get("tokens") or [],
        }
        if not isinstance(desc["tokens"], list):
            desc["tokens"] = []
        out.append(desc)
    return out


def _catalog_str(catalog: list[dict]) -> str:
    slim = [{k: d[k] for k in ("app_id", "name", "description", "dept", "tokens") if d.get(k)}
            for d in catalog]
    return _json_line(slim, 12000)


def execute_capability_match(
    *,
    catalog_state=None,
    op="match",
    goal="",
    catalog_json="[]",
    apps_text="",
    add_json="{}",
    boost_json="{}",
    min_score=_DEFAULT_MIN_SCORE,
    stopwords=True,
    max_apps=_DEFAULT_MAX_APPS,
    max_matches=_DEFAULT_MAX_MATCHES,
    max_steps=_DEFAULT_MAX_STEPS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_apps = _clamp_int(max_apps, _DEFAULT_MAX_APPS, 1, _HARD_MAX_APPS)
    max_matches = _clamp_int(max_matches, _DEFAULT_MAX_MATCHES, 1, _HARD_MAX_MATCHES)
    max_steps = _clamp_int(max_steps, _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    op = op if op in _VALID_OPS else "match"
    goal = _clean_str(goal, max_chars * 4)
    agent_id = _clean_str(agent_id, 64)
    stopwords = bool(stopwords)
    truncated = False
    deadline = time.monotonic() + timeout_seconds
    bad_min = False
    ms = _clamp_float(min_score, _DEFAULT_MIN_SCORE, 0.0, 100.0)
    try:
        raw_ms = float(min_score)
        if math.isnan(raw_ms) or math.isinf(raw_ms) or raw_ms < 0 or raw_ms > 100:
            bad_min = True
    except (TypeError, ValueError):
        bad_min = True

    catalog = _seed_catalog(catalog_state) if catalog_state else []

    def done(ok, err="", *, matches=None, selected=None, steps=None, gaps=None,
             recipe=None, validate=None, apps=None):
        result = {
            "success": ok,
            "op": op,
            "goal": goal,
            "catalog_size": len(catalog),
            "matches": matches or [],
            "selected": selected or [],
            "steps": steps or [],
            "gaps": gaps or [],
            "recipe_params": recipe or {},
            "validate_params": validate or {},
            "apps": apps or [],
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "catalog_state": _catalog_str(catalog),
            "past_action_summary": (
                f"capability_match: {op} goal={goal[:32]!r} catalog={len(catalog)} "
                f"matches={len(matches or [])} steps={len(steps or [])} gaps={len(gaps or [])}"
            ) if ok else f"capability_match failed: {err}",
        }
        return result

    if bad_min:
        return done(False, "min_score must be a number in [0, 100].")

    if op == "clear":
        catalog = []
        return done(True)
    if op == "list":
        apps = [{"app_id": d["app_id"], "dept": d.get("dept", "")} for d in catalog[:max_matches]]
        if len(catalog) > max_matches:
            truncated = True
        return done(True, apps=apps)

    if op == "set_catalog":
        raw_json = str(catalog_json or "").strip()
        if raw_json and raw_json != "[]":
            parsed, ok, over = _parse_descriptors(raw_json, max_apps, max_chars, stopwords)
        else:
            parsed, ok, over = _parse_apps_text(apps_text, max_apps, max_chars, stopwords)
        truncated = truncated or over
        if not ok:
            return done(False, "catalog_json must be a JSON list of {app_id, ...}; apps_text needs 'app_id - description' lines.")
        catalog = parsed
        return done(True)

    if op == "add_app":
        single = _parse_obj(add_json)
        parsed, ok, over = _parse_descriptors([single] if single else [], 1, max_chars, stopwords)
        truncated = truncated or over
        if not ok or not parsed:
            return done(False, "add_json must be a single {app_id, ...} descriptor.")
        new = parsed[0]
        catalog = [d for d in catalog if d["app_id"] != new["app_id"]]
        if len(catalog) >= max_apps:
            catalog = catalog[: max(0, max_apps - 1)]
            truncated = True
        catalog.append(new)
        return done(True)

    # op == "match"
    if not goal:
        return done(False, "op=match requires a non-empty 'goal'.")
    boost = _parse_boost(boost_json)
    if boost is None:
        return done(False, "boost_json must be a JSON object of term -> numeric weight.")

    goal_terms = _tokens(goal, stopwords)
    if not goal_terms:
        return done(False, "goal has no usable terms (length >= 3 after stopword removal).")

    scored = []
    hit_any = set()
    for desc in catalog:
        if time.monotonic() > deadline:
            truncated = True
            break
        app_tokens = set(desc.get("tokens") or []) or _app_tokens(desc, stopwords)
        matched = []
        score = 0.0
        for term in goal_terms:
            if term in app_tokens:
                matched.append(term)
                hit_any.add(term)
                base = 2.0 if term in set(_tokens(desc.get("app_id", ""), False)) else 1.0
                score += base * boost.get(term, 1.0)
        if not matched:
            continue
        score = round(score / math.sqrt(len(goal_terms)), 3)
        reason = "matches: " + ", ".join(matched)
        reason, was, _ = truncate_text(reason, max_chars=max_chars, marker="...")
        truncated = truncated or was
        scored.append((score, desc["app_id"], {
            "app_id": desc["app_id"],
            "score": score,
            "matched_terms": matched[:max_matches],
            "dept": desc.get("dept", ""),
            "reason": reason,
        }))
    scored.sort(key=lambda t: (-t[0], t[1]))
    if len(scored) > max_matches:
        truncated = True
    matches = [row for _, _, row in scored[:max_matches]]
    selected = [row["app_id"] for row in matches if row["score"] >= ms][:max_matches]

    chosen = [row for row in matches if row["app_id"] in set(selected)]
    def _phase(row):
        return (_DEPT_PHASE.get(row.get("dept", ""), 5), -row["score"], row["app_id"])
    chosen.sort(key=_phase)
    if len(chosen) > max_steps:
        truncated = True
    chosen = chosen[:max_steps]
    steps = [{"app_id": row["app_id"], "role": row["reason"], "params": {}} for row in chosen]

    gaps = [term for term in goal_terms if term not in hit_any][:max_matches]
    if len([t for t in goal_terms if t not in hit_any]) > len(gaps):
        truncated = True

    recipe = {}
    validate = {}
    if steps:
        short_goal, was, _ = truncate_text(goal, max_chars=max_chars, marker="...")
        truncated = truncated or was
        # recipe_book.save reads the `steps` list (also accepts a JSON string in
        # `steps`); `steps_json` is kept as a capped ready-to-paste string sketch.
        recipe = {
            "op": "save",
            "name": short_goal,
            "steps": [{"app_id": s["app_id"], "params": {}} for s in steps],
            "steps_json": _json_line(steps, max_chars * 20),
        }
        validate = {"steps": [{"app_id": s["app_id"], "params": {}} for s in steps]}
    return done(True, matches=matches, selected=selected, steps=steps, gaps=gaps,
                recipe=recipe, validate=validate)


def generate_capability_match_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")
    res = result if isinstance(result, dict) else {}
    agent = _clean_str(params.get("agent_id") or res.get("agent_id"), 64)
    request_lines = []
    if agent:
        request_lines.append(f"  Agent: {agent}")
    if params.get("op") or res.get("op"):
        request_lines.append(f"  Op: {_clean_str(params.get('op') or res.get('op'), 32)}")

    def success_lines(r: dict):
        matches = r.get("matches", [])
        steps = r.get("steps", [])
        gaps = r.get("gaps", [])
        lines = [
            f"  Goal: {_clean_str(r.get('goal'), 120)!r}  Catalog: {r.get('catalog_size', 0)}  "
            f"Matches: {len(matches)}  Steps: {len(steps)}  Gaps: {len(gaps)}",
        ]
        for i, row in enumerate(matches[:12], 1):
            if not isinstance(row, dict):
                continue
            lines.append(f"  {i}. {row.get('app_id')} {row.get('score')} - {_clean_str(row.get('reason'), 160)}")
        if r.get("recipe_params"):
            lines.append(f"  Next: {_json_line(r['recipe_params'], 400)}")
        if gaps:
            lines.append(f"  Gaps: {', '.join(str(g) for g in gaps[:12])}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "capability_match",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"op":"set_catalog","catalog_json":"[{\\"app_id\\":\\"fetch_url\\",\\"description\\":\\"fetch a URL\\"}]"}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class CapabilityMatchHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_capability_match_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "capability_match") or {}
            except Exception:
                config = {}

        state = params.get("catalog_state")
        if not isinstance(state, (dict, str)):
            state = None
            for tab in _live_tabs(ctx, agent_id):
                if tab.get("app_id") == "capability_match" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("catalog_state")
                    if isinstance(candidate, (dict, str)):
                        state = candidate
                        break

        result = execute_capability_match(
            catalog_state=state,
            op=params.get("op", "match") or "match",
            goal=params.get("goal", "") or "",
            catalog_json=params.get("catalog_json", "[]"),
            apps_text=params.get("apps_text", "") or "",
            add_json=params.get("add_json", "{}"),
            boost_json=params.get("boost_json", "{}"),
            min_score=params.get("min_score", config.get("min_score", _DEFAULT_MIN_SCORE)),
            stopwords=params.get("stopwords", config.get("stopwords", True)),
            max_apps=params.get("max_apps", config.get("max_apps", _DEFAULT_MAX_APPS)),
            max_matches=params.get("max_matches", config.get("max_matches", _DEFAULT_MAX_MATCHES)),
            max_steps=params.get("max_steps", config.get("max_steps", _DEFAULT_MAX_STEPS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "catalog_state"
            }
            result["_update_tabs"] = [{
                "app_id": "capability_match",
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "catalog_state": result.get("catalog_state", ""),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "capability_match ran"
        return f"capability_match failed: {result.get('error', 'unknown error')}"


def _field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _normalise_tab(rec, max_chars: int = 200) -> dict:
    params = {}
    raw_params = _field(rec, "params")
    if raw_params:
        try:
            params = json.loads(raw_params) or {}
        except (ValueError, TypeError):
            params = {}
    if not isinstance(params, dict):
        params = {}
    return {
        "app_id": _clean_str(_field(rec, "app_id"), 64),
        "tab_label": _clean_str(_field(rec, "tab_label"), 80) or None,
        "params": params,
    }


def _live_tabs(ctx, agent_id: str, max_tabs: int = 40) -> list[dict]:
    """Read the agent's open tabs through the injected context (read-only)."""
    if not agent_id or ctx is None:
        return []
    list_tabs = getattr(ctx, "list_open_tabs", None)
    if callable(list_tabs):
        try:
            rows = list_tabs(agent_id, max_tabs=max_tabs)
            if isinstance(rows, list):
                return [_normalise_tab(r) for r in rows]
        except Exception:
            pass
    mgr = getattr(ctx, "_agent_app_mgr", None)
    records = None
    finder = getattr(mgr, "list_open_apps", None)
    if callable(finder):
        try:
            records = finder(agent_id)
        except Exception:
            records = None
    if records is None:
        query = getattr(getattr(mgr, "_svc", None), "query", None)
        if callable(query):
            try:
                records = query(
                    "SELECT app_id, tab_label, params FROM agent_open_apps "
                    "WHERE agent_id = ? ORDER BY opened_at LIMIT ?",
                    (agent_id, max_tabs),
                )
            except Exception:
                records = None
    return [_normalise_tab(r, 200) for r in (records or [])]
