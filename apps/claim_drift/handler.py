"""Per-agent tab-state cross-turn claim-verdict stability tracker.

Extension-only: imports are limited to AppHandler + apps._lib.*. From a capped
list of claim_verdict-shaped snapshots (no I/O, no network) each claim is keyed
(explicit id or a normalized token signature), its stance/confidence history is
built, and it is classified flipped/escalated/eroded/stable/new/single with
contested + trustworthy flags and ready-to-paste query_planner / claim_verdict /
answer_seed hand-offs. The last report is echoed to this app's own tab via
_update_tabs under the same _tab_label so it survives the per-turn context
rebuild (tab-authoritative — issue #115; the module-local _STATE map is a
fallback only). No filesystem, network or shell I/O, no code execution and no
writes to any other tab. Stdlib json/re only; no new helper.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "claim_drift"
_OPS = {"analyze", "clear"}
_STANCES = {"supported", "refuted", "uncertain"}
_STATUS_ORDER = ("flipped", "escalated", "eroded", "stable", "new", "single")

_DEFAULT_CONFIDENCE_DELTA = 15
_HARD_CONFIDENCE_DELTA = 50
_DEFAULT_MAX_SNAPSHOTS = 12
_HARD_MAX_SNAPSHOTS = 30
_DEFAULT_MAX_CLAIMS = 30
_HARD_MAX_CLAIMS = 60
_DEFAULT_MAX_ROWS = 30
_HARD_MAX_ROWS = 60
_DEFAULT_MAX_CHARS = 240
_HARD_MAX_CHARS = 500

_MAX_SOURCES = 12
_SIG_TOKENS = 8
_HANDOFF_CHARS = 900
_INTERFACE_LINES = 50
_STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with",
    "is", "are", "was", "were", "be", "this", "that", "it", "as", "by",
})
_TOKEN = re.compile(r"[a-z0-9]+")

_EMPTY_HINT = (
    'Not executed yet. Run execute with {"op": "analyze", "snapshots": '
    '[{"label": "s1", "verdicts": [{"claim": "...", "stance": "supported"}]}, '
    '{"label": "s2", "verdicts": [...]}]}.'
)

# Fallback only; tab state (drift_state param / own tab) is authoritative.
_STATE: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _cap_ex(value, max_chars: int):
    """Return (capped single-line text, was_truncated)."""
    if value is None:
        return "", False
    text = " ".join(str(value).split())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, bool(tr)


def _cap(value, max_chars: int) -> str:
    return _cap_ex(value, max_chars)[0]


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


def _signature(text: str, max_chars: int) -> str:
    tokens = [t for t in _TOKEN.findall(text.casefold()) if t not in _STOPWORDS]
    tokens = tokens[:_SIG_TOKENS]
    return "sig:" + "_".join(sorted(tokens)) if tokens else "sig:_empty"


def _entry_key(item: dict, max_chars: int) -> str:
    raw_id = item.get("id")
    if raw_id not in (None, ""):
        ident = _cap(raw_id, max_chars)
        if ident:
            return "id:" + ident
    return _signature(str(item.get("claim") or ""), max_chars)


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "snapshot_count": 0, "claim_count": 0, "claims": [],
        "counts": {k: 0 for k in _STATUS_ORDER}, "flipped": [], "contested": [],
        "trustworthy": False, "refresh_params": "", "review_params": "",
        "seed_params": "", "truncated": False,
    }


def _decode_snapshots(raw, max_snapshots: int, max_chars: int, max_rows: int):
    """Return (snapshots, truncated, error).

    Snapshots are [{label, verdicts:[{key,claim,stance,confidence,sources}]}]
    in turn order; only the LATEST max_snapshots are kept when over cap.
    """
    if raw is None or raw == "" or raw == []:
        return [], False, "snapshots is required for op=analyze"
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return [], False, "snapshots must be a valid JSON list"
    if not isinstance(data, list) or not data:
        return [], False, "snapshots must be a non-empty list"

    truncated = False
    if len(data) > max_snapshots:
        data = data[-max_snapshots:]
        truncated = True

    snapshots: list[dict] = []
    for idx, snap in enumerate(data, 1):
        if not isinstance(snap, dict):
            return [], False, "each snapshot must be an object"
        label, ltr = _cap_ex(snap.get("label") or f"s{idx}", max_chars)
        truncated = truncated or ltr
        raw_verdicts = snap.get("verdicts") or []
        if not isinstance(raw_verdicts, list):
            return [], False, "snapshot verdicts must be a list"
        if len(raw_verdicts) > max_rows:
            raw_verdicts = raw_verdicts[-max_rows:]
            truncated = True
        verdicts: list[dict] = []
        for item in raw_verdicts:
            if not isinstance(item, dict):
                return [], False, "each verdict must be an object"
            claim, ctr = _cap_ex(item.get("claim") or item.get("text"), max_chars)
            if not claim:
                return [], False, "verdict claim is required"
            stance = str(item.get("stance") or "").strip().lower()
            if stance not in _STANCES:
                return [], False, f"unknown stance {stance!r} (want supported|refuted|uncertain)"
            conf_raw = item.get("confidence")
            confidence = None
            if conf_raw not in (None, ""):
                try:
                    conf = int(conf_raw)
                    confidence = max(0, min(100, conf))
                except (TypeError, ValueError):
                    return [], False, "confidence must be an integer 0-100"
            src_raw = item.get("sources") or []
            if not isinstance(src_raw, list):
                return [], False, "verdict sources must be a list"
            sources = []
            for src in src_raw[:_MAX_SOURCES]:
                text, strn = _cap_ex(src, max_chars)
                truncated = truncated or strn
                if text:
                    sources.append(text)
            if len(src_raw) > _MAX_SOURCES:
                truncated = True
            verdicts.append({
                "key": _entry_key(item, max_chars), "claim": claim,
                "stance": stance, "confidence": confidence,
                "sources": sources,
            })
        snapshots.append({"label": label, "verdicts": verdicts, "index": idx - 1})
    return snapshots, truncated, ""


def _handoff(obj: dict):
    """Return (capped JSON string, truncated)."""
    text, tr, _total = truncate_text(
        json.dumps(obj, ensure_ascii=False), max_chars=_HANDOFF_CHARS, marker="",
    )
    return text, bool(tr)


def _analyze(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}

    threshold, ok1 = _parse_cap(
        params.get("confidence_delta", config.get("confidence_delta", _DEFAULT_CONFIDENCE_DELTA)),
        _DEFAULT_CONFIDENCE_DELTA, 5, _HARD_CONFIDENCE_DELTA,
    )
    max_snapshots, ok2 = _parse_cap(
        params.get("max_snapshots", config.get("max_snapshots", _DEFAULT_MAX_SNAPSHOTS)),
        _DEFAULT_MAX_SNAPSHOTS, 1, _HARD_MAX_SNAPSHOTS,
    )
    max_claims, ok3 = _parse_cap(
        params.get("max_claims", config.get("max_claims", _DEFAULT_MAX_CLAIMS)),
        _DEFAULT_MAX_CLAIMS, 1, _HARD_MAX_CLAIMS,
    )
    max_rows, ok4 = _parse_cap(
        params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
        _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS,
    )
    max_chars, ok5 = _parse_cap(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )

    def failed(err: str) -> dict:
        work = dict(state)
        work.update({"has_executed": True, "last_op": "analyze", "last_error": err})
        return {
            "success": False, "op": "analyze", "error": err,
            "snapshot_count": 0, "claim_count": 0, "claims": [],
            "counts": {k: 0 for k in _STATUS_ORDER}, "flipped": [], "contested": [],
            "trustworthy": False, "refresh_params": "", "review_params": "",
            "seed_params": "", "truncated": False,
            "past_action_summary": f"claim_drift failed: {err}", "_state": work,
        }

    if not (ok1 and ok2 and ok3 and ok4 and ok5):
        return failed("confidence_delta/max_snapshots/max_claims/max_rows/max_chars must be integers in range")

    snapshots, tr_in, err = _decode_snapshots(
        params.get("snapshots"), max_snapshots, max_chars, max_rows,
    )
    if err:
        return failed(err)
    truncated = tr_in
    last_index = len(snapshots) - 1

    # Build per-key history in turn order. Duplicate keys in one snapshot: keep
    # the latest occurrence and note a reason.
    order: list[str] = []
    history: dict[str, list[dict]] = {}
    claims: dict[str, dict] = {}
    dup_notes: dict[str, list[str]] = {}
    for snap in snapshots:
        seen: set[str] = set()
        for v in snap["verdicts"]:
            key = v["key"]
            if key not in order:
                if len(order) >= max_claims:
                    truncated = True
                    continue
                order.append(key)
                history[key] = []
                claims[key] = {"claim": v["claim"]}
            if key in seen:
                note = f"duplicate {snap['label']} kept latest"
                dup_notes.setdefault(key, []).append(_cap(note, max_chars))
                history[key][-1] = {
                    "label": snap["label"], "stance": v["stance"],
                    "confidence": v["confidence"], "index": snap["index"],
                    "sources": v["sources"],
                }
                continue
            seen.add(key)
            history[key].append({
                "label": snap["label"], "stance": v["stance"],
                "confidence": v["confidence"], "index": snap["index"],
                "sources": v["sources"],
            })

    rows: list[dict] = []
    counts = {k: 0 for k in _STATUS_ORDER}
    flipped_keys: list[str] = []
    contested_keys: list[str] = []
    for key in order:
        hist = history[key]
        first, last = hist[0], hist[-1]
        first_stance, last_stance = first["stance"], last["stance"]
        flips = sum(1 for a, b in zip(hist, hist[1:]) if a["stance"] != b["stance"])
        conf_delta = None
        if first["confidence"] is not None and last["confidence"] is not None:
            conf_delta = last["confidence"] - first["confidence"]

        if flips >= 1:
            status = "flipped"
            flip = next((a, b) for a, b in zip(hist, hist[1:]) if a["stance"] != b["stance"])
            reason = f"{flip[0]['stance']}→{flip[1]['stance']} at {flip[1]['label']}"
        elif conf_delta is not None and conf_delta <= -threshold:
            status = "eroded"
            reason = f"confidence_delta={conf_delta}"
        elif conf_delta is not None and conf_delta >= threshold:
            status = "escalated"
            reason = f"confidence_delta=+{conf_delta}"
        elif hist[0]["index"] == last_index:
            status = "new"
            reason = f"first seen at {first['label']}"
        elif len(hist) >= 2:
            status = "stable"
            reason = f"same stance across {len(hist)} snapshots"
        else:
            status = "single"
            reason = "seen once"
        _, rtr = _cap_ex(reason, max_chars)
        truncated = truncated or rtr
        if dup_notes.get(key):
            reason += "; " + _cap("; ".join(dup_notes[key][:2]), max_chars)
        counts[status] += 1

        if flips >= 1:
            flipped_keys.append(key)
        if first_stance != last_stance or flips >= 2:
            contested_keys.append(key)

        hrows = []
        for h in hist[:max_rows]:
            conf = h["confidence"]
            hrows.append(f"{h['label']}:{h['stance']}({conf if conf is not None else '-'})")
        if len(hist) > max_rows:
            truncated = True
        rows.append({
            "key": key, "claim": claims[key]["claim"], "status": status,
            "first_stance": first_stance, "last_stance": last_stance,
            "confidence_delta": conf_delta, "flips": flips,
            "history": hrows[:max_rows], "reason": _cap(reason, max_chars),
        })
    if len(rows) > max_rows:
        rows = rows[:max_rows]
        truncated = True

    flipped_keys = flipped_keys[:max_rows]
    contested_keys = contested_keys[:max_rows]

    latest = snapshots[-1]["verdicts"]
    trustworthy = not flipped_keys and not contested_keys
    if trustworthy:
        for v in latest:
            if v["stance"] == "uncertain":
                trustworthy = False
                break
            if v["confidence"] is not None and v["confidence"] < threshold:
                trustworthy = False
                break

    if flipped_keys or contested_keys:
        targets = list(dict.fromkeys(flipped_keys + contested_keys))[:max_rows]
        texts = [r["claim"] for r in rows if r["key"] in targets][:max_rows]
        refresh_obj = {
            "queries": texts,
            "ops": [{"op": "add_query", "query": t} for t in texts],
        }
    else:
        refresh_obj = {"queries": [], "hint": "No flipped or contested claims — nothing to re-search."}

    review_obj = {"op": "set", "claim": "", "evidence": []}
    for key in contested_keys:
        row = next((r for r in rows if r["key"] == key), None)
        if not row:
            continue
        hist = history[key]
        last = hist[-1]
        evidence = [
            {"source": src, "stance": "supports", "text": src}
            for src in last["sources"][:_MAX_SOURCES]
        ]
        review_obj = {"op": "set", "claim": row["claim"], "evidence": evidence}
        break

    seed_verdicts = []
    for v in latest:
        if v["stance"] == "refuted":
            continue
        citations = [
            {"source": src, "stance": "supports"} for src in v["sources"][:_MAX_SOURCES]
        ]
        seed_verdicts.append({
            "name": v["key"], "claim": v["claim"], "verdict": v["stance"],
            "citations": citations,
        })
    seed_verdicts = seed_verdicts[:max_rows]
    seed_obj = {
        "op": "build",
        "verdicts": seed_verdicts,
        "verdicts_json": json.dumps(seed_verdicts, ensure_ascii=False),
    }

    refresh_params, t1 = _handoff(refresh_obj)
    review_params, t2 = _handoff(review_obj)
    seed_params, t3 = _handoff(seed_obj)
    truncated = truncated or t1 or t2 or t3

    summary = (
        f"claim_drift: analyze -> snapshots={len(snapshots)} claims={len(rows)} "
        f"flipped={counts['flipped']} trustworthy={'yes' if trustworthy else 'no'}"
    )
    next_state = {
        "has_executed": True, "last_op": "analyze", "last_error": "",
        "snapshot_count": len(snapshots), "claim_count": len(rows),
        "claims": rows, "counts": counts, "flipped": flipped_keys,
        "contested": contested_keys, "trustworthy": trustworthy,
        "refresh_params": refresh_params, "review_params": review_params,
        "seed_params": seed_params, "truncated": truncated,
    }
    return {
        "success": True, "op": "analyze", "snapshot_count": len(snapshots),
        "claim_count": len(rows), "claims": rows, "counts": counts,
        "flipped": flipped_keys, "contested": contested_keys,
        "trustworthy": trustworthy, "refresh_params": refresh_params,
        "review_params": review_params, "seed_params": seed_params,
        "truncated": truncated, "past_action_summary": summary,
        "_state": next_state,
    }


def execute_claim_drift(params: dict, config: dict, state: dict) -> dict:
    """Dispatch op=analyze/clear. Tab state is read-only; result carries the new state."""
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    op = str(params.get("op") or "analyze").strip().lower()

    if op not in _OPS:
        work = dict(state)
        work.update({"has_executed": True, "last_op": op,
                     "last_error": f"Unknown op: {op}"})
        return {
            "success": False, "op": op, "error": f"Unknown op: {op}",
            "snapshot_count": 0, "claim_count": 0, "claims": [],
            "counts": {k: 0 for k in _STATUS_ORDER}, "flipped": [], "contested": [],
            "trustworthy": False, "refresh_params": "", "review_params": "",
            "seed_params": "", "truncated": False,
            "past_action_summary": f"claim_drift failed: Unknown op: {op}",
            "_state": work,
        }
    if op == "clear":
        return {
            "success": True, "op": "clear", "snapshot_count": 0, "claim_count": 0,
            "claims": [], "counts": {k: 0 for k in _STATUS_ORDER},
            "flipped": [], "contested": [], "trustworthy": False,
            "refresh_params": "", "review_params": "", "seed_params": "",
            "truncated": False, "past_action_summary": "claim_drift: cleared",
            "_state": _empty_state(),
        }
    return _analyze(params, config, state)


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


def generate_drift_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = _load_state(params.get("drift_state"))
    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    result = None
    if has_executed:
        result = {"success": not last_error, "error": last_error}

    counts = state.get("counts") or {}
    claims = state.get("claims") if isinstance(state.get("claims"), list) else []
    flipped = state.get("flipped") if isinstance(state.get("flipped"), list) else []
    contested = state.get("contested") if isinstance(state.get("contested"), list) else []
    request_lines = [
        f"  Snapshots: {state.get('snapshot_count', 0)}  "
        f"Claims: {state.get('claim_count', 0)}  "
        f"Trustworthy: {'yes' if state.get('trustworthy') else 'no'}",
        "  "
        + " ".join(f"{k}={counts.get(k, 0)}" for k in _STATUS_ORDER),
    ]
    if flipped:
        request_lines.append(f"  Flipped: {', '.join(flipped[:8])}")
    if contested:
        request_lines.append(f"  Contested: {', '.join(contested[:8])}")
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(_res: dict):
        lines: list[str] = []
        for row in claims[:20]:
            if not isinstance(row, dict):
                continue
            lines.append(
                f"  {row.get('key', '')} — {row.get('status', '')} "
                f"({row.get('reason', '')})"
            )
        handoff = (
            state.get("refresh_params") or state.get("review_params")
            or state.get("seed_params") or ""
        )
        if handoff:
            lines.append("  Next: " + _cap(handoff, 360))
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


def _row_get(row, key: str, default=None):
    """Read a field from a dict or a sqlite3.Row."""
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
            params = json.loads(raw) if raw else {}
        except Exception:
            continue
        if app_id != _APP_ID:
            continue
        if tab_label and label and label != tab_label:
            continue
        if isinstance(params, dict) and isinstance(params.get("drift_state"), dict):
            return params["drift_state"]
    return {}


class ClaimDriftHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_drift_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = _load_state(params.get("drift_state"))
        if not state:
            state = _tab_state(
                getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""),
            )
        if not state:
            state = _STATE.get(key, {})

        result = execute_claim_drift(params, config=config, state=state)
        new_state = result.pop("_state", {})
        _STATE[key] = dict(new_state)

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "drift_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"claim_drift: {result.get('op', 'analyze')}"
        )
