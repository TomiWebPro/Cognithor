"""Read-only deterministic tab-hygiene auditor for Cognithor (media dept).

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
Accepts a capped explicit `tabs_json` descriptor list (primary offline path) or
an optional allowlisted live-tab read via the injected context (id/label/app/
size/turn fields only, with offline fallback). Classifies each tab by staleness,
empty/staged/duplicate/oversized flags, estimates reclaimable chars and emits a
capped close_list plus a ready-to-paste close_tab hint sequence. Read-only:
never mutates a tab other than this app's own (last-summary echo). No I/O.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_STALE_TURNS = 3
_HARD_STALE_TURNS = 100
_DEFAULT_OVERSIZED = 8000
_HARD_OVERSIZED = 20000
_DEFAULT_MAX_TABS = 60
_HARD_MAX_TABS = 100
_DEFAULT_MAX_CLOSE = 20
_HARD_MAX_CLOSE = 50
_DEFAULT_MAX_CHARS = 300
_HARD_MAX_CHARS = 1000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_HARD_TAB_CHARS = 1_000_000
_HARD_TURN = 1_000_000
_INTERFACE_LINES = 50
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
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
    """Canonical compact-JSON-then-cap body (issue #158 stand-in).

    Byte-identical to data_profile and plan_validate until gate lands
    apps._lib.output.json_line. Keep this body unchanged.
    """
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text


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


def _field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _live_records(ctx, agent_id: str, max_tabs: int) -> list[dict]:
    """Read-only allowlisted live-tab read through the injected context."""
    if not agent_id or ctx is None:
        return []
    mgr = getattr(ctx, "_agent_app_mgr", None)
    svc = getattr(mgr, "_svc", None)
    query = getattr(svc, "query", None)
    rows = None
    if callable(query):
        try:
            rows = query(
                "SELECT id, app_id, tab_label, params, interface_text FROM agent_open_apps "
                "WHERE agent_id = ? ORDER BY opened_at LIMIT ?",
                (agent_id, max_tabs),
            )
        except Exception:
            rows = None
    if rows is None:
        finder = getattr(mgr, "list_open_apps", None)
        if callable(finder):
            try:
                rows = finder(agent_id) or []
            except Exception:
                rows = []
    out = []
    for rec in rows[:max_tabs]:
        raw_params = _field(rec, "params")
        params = _parse_obj(raw_params) or {}
        itext = _field(rec, "interface_text") or ""
        out.append({
            "id": _field(rec, "id") or "",
            "tab_label": _field(rec, "tab_label") or "",
            "app_id": _field(rec, "app_id") or "",
            "params": params,
            "chars": len(itext) if isinstance(itext, str) else 0,
        })
    return out


def _live_descriptors(records: list[dict]) -> list[dict]:
    """Turn live-tab records into capped audit descriptors (allowlisted fields)."""
    out = []
    for rec in records:
        params = rec.get("params") or {}
        out.append({
            "id": rec.get("id", ""),
            "label": rec.get("tab_label", ""),
            "app_id": rec.get("app_id", ""),
            "chars": rec.get("chars", 0),
            "updated_turn": params.get("updated_turn", 0),
            "executed": bool(params.get("result") or params.get("last_result")
                             or params.get("executed", False)),
            "staged": bool(params.get("staged", False)),
        })
    return out


def _parse_tabs(raw, max_tabs: int):
    """Return (descriptors, malformed, truncated)."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return [], False, False
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return [], True, False
        if not isinstance(parsed, list):
            return [], True, False
        items = parsed
    else:
        return [], True, False
    truncated = len(items) > max_tabs
    return items[:max_tabs], False, truncated


def _state_str(summary: dict) -> str:
    return _json_line(summary, 12000)


def execute_context_audit(
    *,
    tabs_json=None,
    audit_state=None,
    op="audit",
    current_turn=0,
    stale_turns=_DEFAULT_STALE_TURNS,
    oversized_chars=_DEFAULT_OVERSIZED,
    include_fresh=False,
    max_tabs=_DEFAULT_MAX_TABS,
    max_close=_DEFAULT_MAX_CLOSE,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
    live_records=None,
    live_own_state=None,
) -> dict:
    stale_turns = _clamp_int(stale_turns, _DEFAULT_STALE_TURNS, 1, _HARD_STALE_TURNS)
    oversized_chars = _clamp_int(oversized_chars, _DEFAULT_OVERSIZED, 100, _HARD_OVERSIZED)
    max_tabs = _clamp_int(max_tabs, _DEFAULT_MAX_TABS, 1, _HARD_MAX_TABS)
    max_close = _clamp_int(max_close, _DEFAULT_MAX_CLOSE, 1, _HARD_MAX_CLOSE)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    agent_id = _clean_str(agent_id, 64)
    include_fresh = bool(include_fresh)
    truncated = False
    deadline = time.monotonic() + timeout_seconds

    summary = _parse_obj(audit_state) if audit_state else {}
    if not isinstance(summary, dict):
        summary = {}
    if not summary and live_own_state:
        candidate = _parse_obj(live_own_state)
        if isinstance(candidate, dict):
            summary = candidate

    def done(ok, err="", *, rows=None, close=None, tab_count=0, total=0, reclaim=0,
             stale=0, dups=0, oversized=0, hint=""):
        result = {
            "success": ok,
            "op": op,
            "tab_count": tab_count,
            "total_chars": total,
            "reclaimable_chars": reclaim,
            "stale_count": stale,
            "duplicate_count": dups,
            "oversized_count": oversized,
            "rows": rows or [],
            "close_list": close or [],
            "close_hint": hint,
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "audit_state": _state_str(summary),
            "past_action_summary": (
                f"context_audit: tabs={tab_count} chars={total} reclaimable={reclaim} stale={stale}"
            ) if ok else f"context_audit failed: {err}",
        }
        return result

    if op not in ("audit", "clear"):
        return done(False, f"Unknown op: {op!r}.")

    if op == "clear":
        summary = {}
        return done(True)

    descriptors, malformed, tab_cap = _parse_tabs(tabs_json, max_tabs)
    if not descriptors and isinstance(live_records, list) and live_records:
        descriptors = _live_descriptors(live_records[:max_tabs])
        tab_cap = tab_cap or len(live_records) > max_tabs
    truncated = truncated or tab_cap
    if malformed:
        return done(False, "tabs_json must be a JSON array of tab descriptors.")
    if not descriptors:
        return done(False, "No tabs to audit: supply tabs_json or open tabs for this agent.")

    clean = []
    for raw in descriptors:
        if not isinstance(raw, dict):
            return done(False, "Each tab descriptor must be an object with an 'id'.")
        tid = _clean_str(raw.get("id"), 64)
        if not tid:
            return done(False, "Each tab descriptor requires a non-empty 'id'.")
        clean.append({
            "id": tid,
            "label": _clean_str(raw.get("label"), 80) or tid,
            "app_id": _clean_str(raw.get("app_id"), 64),
            "chars": _clamp_int(raw.get("chars", 0), 0, 0, _HARD_TAB_CHARS),
            "updated_turn": _clamp_int(raw.get("updated_turn", 0), 0, 0, _HARD_TURN),
            "executed": bool(raw.get("executed", True)),
            "staged": bool(raw.get("staged", False)),
            "body": _clean_str(raw.get("body") or raw.get("text") or raw.get("result"), 200),
        })

    turn = _clamp_int(current_turn, 0, 0, _HARD_TURN)
    if turn == 0:
        turn = max(t["updated_turn"] for t in clean)

    seen_signatures = set()
    seen_bodies = set()
    rows = []
    candidates = []
    stale = dups = oversized = 0
    total = 0
    for tab in clean:
        if time.monotonic() > deadline:
            truncated = True
            break
        total += tab["chars"]
        signature = (tab["app_id"].lower() + "|" + tab["label"].lower())
        body_sig = (tab["chars"], tab["body"][:200]) if tab["body"] else None
        is_dup = False
        dup_of = ""
        if signature in seen_signatures:
            is_dup = True
            dup_of = "signature"
        elif body_sig is not None and body_sig in seen_bodies:
            is_dup = True
            dup_of = "body"
        seen_signatures.add(signature)
        if body_sig is not None:
            seen_bodies.add(body_sig)

        if not tab["executed"] and not tab["body"]:
            staleness = "empty"
            base_reason = "not executed; no result/body"
        elif turn - tab["updated_turn"] >= stale_turns:
            staleness = "stale"
            base_reason = f"not updated for {turn - tab['updated_turn']} turns (updated {tab['updated_turn']}, now {turn})"
        else:
            staleness = "fresh"
            base_reason = f"updated {tab['updated_turn']} turn(s) ago"

        flags = []
        if not tab["executed"]:
            flags.append("not_executed")
        if tab["chars"] > oversized_chars:
            flags.append("oversized")
            oversized += 1
        if tab["staged"]:
            flags.append("staged")
        if is_dup:
            flags.append("duplicate")
            dups += 1
        if staleness == "stale":
            stale += 1

        reason = base_reason + ("; duplicate " + dup_of if is_dup else "")
        reason, was, _ = truncate_text(reason, max_chars=max_chars, marker="...")
        truncated = truncated or was
        rows.append({
            "id": tab["id"],
            "label": tab["label"],
            "app": tab["app_id"],
            "chars": tab["chars"],
            "staleness": staleness,
            "flags": flags,
            "reason": reason,
        })

        should_close = staleness in ("empty", "stale") or (
            include_fresh and ("duplicate" in flags or "oversized" in flags)
        )
        if should_close:
            candidates.append((tab["chars"], tab["id"]))

    if len(rows) > max_close * 3:
        pass  # rows are all kept; close_list is the bounded surface
    candidates.sort(key=lambda pair: (-pair[0], pair[1]))
    if len(candidates) > max_close:
        truncated = True
        candidates = candidates[:max_close]
    close_list = [tid for _, tid in candidates]
    reclaim = sum(chars for chars, _ in candidates)
    hint = " ".join(_json_line({"close_tab": tid}, 120) for tid in close_list)

    summary = {
        "op": op,
        "tab_count": len(clean),
        "total_chars": total,
        "reclaimable_chars": reclaim,
        "stale_count": stale,
        "duplicate_count": dups,
        "oversized_count": oversized,
        "close_list": close_list,
        "rows": rows[:max_close * 3],
    }
    return done(True, rows=rows, close=close_list, tab_count=len(clean), total=total,
                reclaim=reclaim, stale=stale, dups=dups, oversized=oversized, hint=hint)


def generate_context_audit_interface(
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
    if params.get("current_turn"):
        request_lines.append(f"  Turn: {_clamp_int(params.get('current_turn'), 0, 0, _HARD_TURN)}")

    def success_lines(r: dict):
        lines = [
            f"  Tabs: {r.get('tab_count', 0)}  Chars: {r.get('total_chars', 0)}  "
            f"Reclaimable: {r.get('reclaimable_chars', 0)}  Stale: {r.get('stale_count', 0)}  "
            f"Dups: {r.get('duplicate_count', 0)}  Oversized: {r.get('oversized_count', 0)}",
        ]
        for row in r.get("rows", [])[:20]:
            if not isinstance(row, dict):
                continue
            flags = ",".join(row.get("flags", [])) or "-"
            lines.append(
                f"  {row.get('id')} {row.get('label')} [{row.get('staleness')}] "
                f"{flags} — {row.get('reason')} ({row.get('chars')})"
            )
        if r.get("close_list"):
            lines.append(f"  Close: {', '.join(r['close_list'])}")
        if r.get("close_hint"):
            lines.append(f"  Next: {r['close_hint']}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "context_audit",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"tabs_json":"[{\\"id\\":\\"t1\\",\\"label\\":\\"Draft\\",\\"app_id\\":\\"answer_draft\\",\\"chars\\":1200,\\"updated_turn\\":1}]", "current_turn": 6}',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class ContextAuditHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_context_audit_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "context_audit") or {}
            except Exception:
                config = {}

        audit_state = params.get("audit_state")
        if not isinstance(audit_state, (dict, str)):
            audit_state = None
        live = _live_records(ctx, agent_id, max_tabs=_clamp_int(
            params.get("max_tabs", config.get("max_tabs", _DEFAULT_MAX_TABS)),
            _DEFAULT_MAX_TABS, 1, _HARD_MAX_TABS,
        )) if not audit_state else []
        live_own = None
        if not audit_state:
            for rec in _live_records(ctx, agent_id, _HARD_MAX_TABS):
                if rec.get("app_id") == "context_audit" and (
                    not tab_label or rec.get("tab_label") == tab_label
                ):
                    live_own = rec.get("params", {}).get("audit_state")
                    break

        result = execute_context_audit(
            tabs_json=params.get("tabs_json"),
            audit_state=audit_state,
            op=params.get("op", "audit") or "audit",
            current_turn=params.get("current_turn", 0),
            stale_turns=params.get("stale_turns", config.get("stale_turns", _DEFAULT_STALE_TURNS)),
            oversized_chars=params.get("oversized_chars", config.get("oversized_chars", _DEFAULT_OVERSIZED)),
            include_fresh=params.get("include_fresh", config.get("include_fresh", False)),
            max_tabs=params.get("max_tabs", config.get("max_tabs", _DEFAULT_MAX_TABS)),
            max_close=params.get("max_close", config.get("max_close", _DEFAULT_MAX_CLOSE)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
            live_records=live,
            live_own_state=live_own,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "audit_state"
            }
            result["_update_tabs"] = [{
                "app_id": "context_audit",
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "audit_state": result.get("audit_state", ""),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "context_audit ran"
        return f"context_audit failed: {result.get('error', 'unknown error')}"
