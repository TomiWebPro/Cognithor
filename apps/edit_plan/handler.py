"""edit_plan — deterministic, read-only pre-edit change-plan assembler.

Turns a ``change_impact`` briefing (plus an optional ``call_site_audit`` result
and optional changed paths) into a capped, ordered, resumable step list. Every
step carries a ready-to-paste param sketch for read_from_file / patch_apply /
test_selector so the coding tools chain instead of overlapping. The step
registry is echoed into this app's own tab via ``_update_tabs`` (tab-authoritative
— no process global). Pure stdlib (``json``/``re``): no file/shell/network I/O,
no execution, no writes to any tab other than its own. Imports only
core.app.app_manager.AppHandler and apps._lib.*.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "edit_plan"
_VALID_OPS = ("build", "add", "reorder", "complete", "list", "get", "clear")
_VALID_STRATEGIES = ("signature", "rename", "delete", "behavior")
_MAX_STEPS_CAP = 80
_MAX_CHARS_CAP = 1000
_INTERFACE_LINES = 50
_INTERFACE_CHARS = 4_000
_EMPTY_HINT = (
    'Not executed yet. Execute with {"op":"build","target":"process_order",'
    '"impact_json":"{\\"definition\\":{\\"file\\":\\"apps/order.py\\",'
    '\\"line\\":12}}"}.'
)
_STRATEGY_ACTION = {
    "signature": "Update signature of {t}",
    "rename": "Rename {t} across all references",
    "delete": "Remove {t} and its references",
    "behavior": "Change behavior of {t} and re-verify callers",
}
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean(value, max_chars: int = 260) -> str:
    text = str(value) if value is not None else ""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text).strip()
    out, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return out


def _app_config_from(params: dict, handler: Optional[AppHandler] = None) -> dict:
    cfg = params.get("_app_config")
    if isinstance(cfg, dict):
        return cfg
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


def _parse_obj(raw):
    """Return a dict for a dict / JSON object, {} for empty, None on malformed."""
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return dict(parsed) if isinstance(parsed, dict) else None
    return None


def _parse_list(raw):
    """Return a list for a list / JSON array, [] for empty, None on malformed."""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        return list(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return list(parsed) if isinstance(parsed, list) else None
    return None


def _field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _normalise_tab(rec) -> dict:
    params = {}
    raw_params = _field(rec, "params")
    if raw_params:
        if isinstance(raw_params, dict):
            params = raw_params
        else:
            try:
                params = json.loads(raw_params) or {}
            except (ValueError, TypeError):
                params = {}
    if not isinstance(params, dict):
        params = {}
    return {
        "app_id": _clean(_field(rec, "app_id"), 64),
        "tab_label": _clean(_field(rec, "tab_label"), 80) or None,
        "params": params,
    }


def _live_tabs(ctx, agent_id: str, max_tabs: int = 40) -> list[dict]:
    """Read this agent's open tabs through the injected context (read-only)."""
    if not agent_id:
        return []
    finder = getattr(ctx, "list_open_tabs", None)
    if callable(finder):
        try:
            rows = finder(agent_id, max_tabs=max_tabs)
            if isinstance(rows, list):
                return [_normalise_tab(r) for r in rows]
        except Exception:
            pass
    mgr = getattr(ctx, "_agent_app_mgr", None)
    records = None
    lister = getattr(mgr, "list_open_apps", None)
    if callable(lister):
        try:
            records = lister(agent_id)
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
    return [_normalise_tab(r) for r in (records or [])]


def _prior_registry(params: dict, handler: Optional[AppHandler],
                    agent_id: str, tab_label) -> dict:
    """Explicit steps_state wins; else read the registry back from our own tab."""
    explicit = params.get("steps_state")
    if explicit is not None:
        if isinstance(explicit, dict):
            state = explicit
        else:
            state = _parse_obj(explicit)
        if state is not None:
            return {
                "target": _clean(state.get("target"), 120),
                "risk": _clean(state.get("risk") or "low", 24) or "low",
                "strategy": _clean(state.get("strategy") or "signature", 24) or "signature",
                "steps": [s for s in (state.get("steps") or []) if isinstance(s, dict)],
            }
    ctx = getattr(handler, "ctx", None)
    for tab in _live_tabs(ctx, agent_id):
        if tab.get("app_id") != _APP_ID:
            continue
        if tab_label and tab.get("tab_label") not in (None, tab_label):
            continue
        candidate = tab["params"].get("steps_state")
        if candidate is None:
            candidate = tab["params"].get("result")
        state = _parse_obj(candidate)
        if state is not None and isinstance(state.get("steps"), list):
            return {
                "target": _clean(state.get("target"), 120),
                "risk": _clean(state.get("risk") or "low", 24) or "low",
                "strategy": _clean(state.get("strategy") or "signature", 24) or "signature",
                "steps": [s for s in state["steps"] if isinstance(s, dict)],
            }
    return {"target": "", "risk": "low", "strategy": "signature", "steps": []}


def _step(sid: str, kind: str, action: str, why: str, params: dict,
          file: str = "", line: int = 0, verify: bool = False,
          max_chars: int = 260, done: bool = False,
          cap_log: Optional[list] = None) -> dict:
    def _cap(value):
        if cap_log is not None and len(str(value)) > max_chars:
            cap_log.append(True)
        return _clean(value, max_chars)

    capped_params = {}
    for key, value in params.items():
        if isinstance(value, str):
            capped_params[key] = _cap(value)
        elif isinstance(value, (list, tuple)):
            capped_params[key] = [_cap(v) for v in value][:20]
        else:
            capped_params[key] = value
    return {
        "id": _clean(sid, 64),
        "order": 0,
        "kind": _clean(kind, 24),
        "file": _cap(file),
        "line": _coerce_int(line, 0, 0, 10_000_000),
        "action": _cap(action),
        "why": _cap(why),
        "params": capped_params,
        "verify": bool(verify),
        "done": bool(done),
    }


def _read_sketch(file: str, line: int, focus_hint: dict) -> dict:
    """paste-ready read_from_file params (filePath is the real param name)."""
    fp = _field(focus_hint, "filePath") or file
    return {"filePath": fp, "file": file, "line": line}


def _safe_callers(call_sites) -> set:
    """Ids of call rows a call_site_audit result already classified as safe."""
    safe = set()
    if not isinstance(call_sites, dict):
        return safe
    for key in ("calls", "rows", "findings", "results"):
        rows = call_sites.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            status = str(row.get("status") or row.get("verdict") or "").lower()
            if status in ("ok", "safe", "pass", "clean"):
                for key in ("id", "file", "path"):
                    if row.get(key):
                        safe.add(str(row[key]))
    if str(call_sites.get("safe", "")).lower() in ("true", "yes", "1"):
        safe.add("*")
    return safe


def _build_steps(params: dict, cfg: dict, target: str, strategy: str,
                 max_steps: int, max_chars: int):
    """Return (steps, hint, risk, truncated, error)."""
    impact_raw = params.get("impact_json", "{}")
    impact_text = "" if impact_raw is None else str(impact_raw).strip()
    if not impact_text or impact_text == "{}" or impact_text == "[]":
        hint = json.dumps(
            {"op": "build", "target": target or "REPLACE_ME", "kind": "symbol",
             "paths": "apps/**/*.py,core/**/*.py"},
            ensure_ascii=False, separators=(",", ":"),
        )
        hint, _, _ = truncate_text(hint, max_chars=max_chars, marker="...")
        return [], hint, "low", False, None

    impact = _parse_obj(impact_text)
    if impact is None:
        return [], "", "low", False, "impact_json must be a JSON object"
    call_sites = _parse_obj(params.get("call_sites_json", "{}"))
    if call_sites is None:
        return [], "", "low", False, "call_sites_json must be a JSON object"
    changed = _parse_list(params.get("changed_paths", "[]"))
    if changed is None:
        return [], "", "low", False, "changed_paths must be a JSON list"
    changed_files = [_clean(p, max_chars) for p in changed if str(p).strip()][:20]

    definition = _field(impact, "definition") or {}
    if not isinstance(definition, dict):
        definition = {}
    focus_hint = _field(impact, "focus_hint") or definition
    if not isinstance(focus_hint, dict):
        focus_hint = {}
    risk = _clean(_field(impact, "risk") or "low", 24) or "low"
    def_file = _clean(_field(definition, "file") or _field(focus_hint, "file"), max_chars)
    def_line = _coerce_int(_field(definition, "line") or _field(focus_hint, "line"), 0, 0, 10_000_000)

    edit_action = _STRATEGY_ACTION.get(strategy, _STRATEGY_ACTION["signature"]).format(t=target or "(target)")
    safe = _safe_callers(call_sites)
    steps: list[dict] = []
    truncated = False
    cap_log: list = []

    if def_file:
        steps.append(_step(
            "read_def", "read", f"Read definition of {target or 'target'} ({def_file}:{def_line})",
            "establish the current definition before editing",
            _read_sketch(def_file, def_line, focus_hint), def_file, def_line,
            max_chars=max_chars, cap_log=cap_log,
        ))
        edit_params = {
            "op": "patch", "file": def_file, "filePath": def_file,
            "diff": f"TODO: {edit_action}", "dry_run": True,
        }
        steps.append(_step(
            "edit_def", "edit", edit_action,
            f"{strategy} change starts at the definition",
            edit_params, def_file, def_line, max_chars=max_chars, cap_log=cap_log,
        ))

    for i, row in enumerate(_field(impact, "refs") or []):
        if not isinstance(row, dict):
            continue
        f = _clean(row.get("file"), max_chars)
        ln = _coerce_int(row.get("line"), 0, 0, 10_000_000)
        key = str(row.get("id") or f)
        already = ("*" in safe) or (key in safe) or (f in safe)
        why = "caller already classified safe by call_site_audit" if already else "call site of the changed symbol"
        steps.append(_step(
            f"call_{i + 1}", "call", f"Update call site {f}:{ln}",
            why, _read_sketch(f, ln, {}), f, ln, max_chars=max_chars, cap_log=cap_log,
        ))

    for i, row in enumerate(_field(impact, "importers") or []):
        if not isinstance(row, dict):
            continue
        f = _clean(row.get("file"), max_chars)
        ln = _coerce_int(row.get("line"), 0, 0, 10_000_000)
        steps.append(_step(
            f"import_{i + 1}", "import", f"Update importer {f}:{ln}",
            "module imports the changed definition",
            _read_sketch(f, ln, {}), f, ln, max_chars=max_chars, cap_log=cap_log,
        ))

    for i, row in enumerate(_field(impact, "tests") or []):
        if not isinstance(row, dict):
            continue
        f = _clean(row.get("file"), max_chars)
        ln = _coerce_int(row.get("line"), 0, 0, 10_000_000)
        steps.append(_step(
            f"test_{i + 1}", "test", f"Update test {f}:{ln}",
            "test references the changed symbol",
            _read_sketch(f, ln, {}), f, ln, max_chars=max_chars, cap_log=cap_log,
        ))

    verify_paths = changed_files or sorted({s["file"] for s in steps if s["file"]})
    steps.append(_step(
        "verify", "verify", f"Run selected tests for {', '.join(verify_paths) or target}",
        "verify every edited file before committing",
        {"op": "map", "paths": verify_paths}, max_chars=max_chars, verify=True,
        cap_log=cap_log,
    ))

    if len(steps) > max_steps:
        truncated = True
        steps = steps[:max_steps]
    truncated = truncated or bool(cap_log)
    for i, step in enumerate(steps, 1):
        step["order"] = i
    return steps, "", risk, truncated, None


def _verify_params(steps: list[dict], max_chars: int) -> dict:
    paths = sorted({s.get("file", "") for s in steps if s.get("file")})
    return {"op": "map", "paths": [p for p in paths][:20]}


def _empty_result(op: str, error: str = "") -> dict:
    return {
        "success": not bool(error), "op": op, "target": "", "risk": "low",
        "step_count": 0, "done_count": 0, "remaining": 0, "steps": [],
        "next": {}, "verify_params": {"op": "map", "paths": []}, "hint": "",
        "overview": "edit_plan: 0 steps (no plan)", "truncated": False,
        "error": error,
        "past_action_summary": (
            f"edit_plan failed: {error}" if error else f"edit_plan: {op} -> 0 steps"
        ),
    }


def execute_edit_plan(params: dict, cfg: dict,
                      handler: Optional[AppHandler] = None) -> dict:
    max_steps = _coerce_int(
        params.get("max_steps", cfg.get("max_steps", 40)), 40, 1, _MAX_STEPS_CAP)
    max_chars = _coerce_int(
        params.get("max_chars", cfg.get("max_chars", 260)), 260, 1, _MAX_CHARS_CAP)

    op = str(params.get("op") or "build").strip().lower()
    if op not in _VALID_OPS:
        return _empty_result(op, f"unknown op: {op} (want {'|'.join(_VALID_OPS)})")

    strategy = str(params.get("strategy", cfg.get("strategy", "signature")) or "signature").strip().lower()
    if strategy not in _VALID_STRATEGIES:
        return _empty_result(op, f"unknown strategy: {strategy}")

    agent_id = _clean(params.get("agent_id"), 64)
    tab_label = params.get("_tab_label") or params.get("tab_label")
    target = _clean(params.get("target"), 120)
    truncated = False
    hint = ""
    view_steps = None  # set by op=get to narrow displayed rows without mutating state

    if op == "clear":
        registry = {"target": "", "risk": "low", "strategy": strategy, "steps": []}
    elif op == "build":
        if not target:
            return _empty_result(op, "target must be a non-empty symbol or module name")
        steps, hint, risk, truncated, error = _build_steps(
            params, cfg, target, strategy, max_steps, max_chars)
        if error:
            return _empty_result(op, error)
        registry = {"target": target, "risk": risk, "strategy": strategy, "steps": steps}
    else:
        registry = _prior_registry(params, handler, agent_id, tab_label)
        if not registry.get("steps"):
            return _empty_result(op, "no plan in tab state (run op=build first)")
        if op == "complete":
            sid = _clean(params.get("id"), 64)
            if not sid:
                return _empty_result(op, "op=complete requires a non-empty 'id'")
            found = False
            for step in registry["steps"]:
                if step.get("id") == sid:
                    step["done"] = True
                    found = True
                    break
            if not found:
                return _empty_result(op, f"unknown step id: {sid}")
        elif op == "get":
            sid = _clean(params.get("id"), 64)
            match = [s for s in registry["steps"] if s.get("id") == sid]
            if not match:
                return _empty_result(op, f"unknown step id: {sid}")
            view_steps = match
        elif op == "add":
            rows = _parse_list(params.get("steps_json", "[]"))
            if rows is None:
                return _empty_result(op, "steps_json must be a JSON list")
            existing_ids = {s.get("id") for s in registry["steps"]}
            steps = list(registry["steps"])
            add_cap_log: list = []
            for raw in rows:
                if len(steps) >= max_steps:
                    truncated = True
                    break
                if not isinstance(raw, dict):
                    continue
                sid = _clean(raw.get("id") or f"step_{len(steps) + 1}", 64)
                if sid in existing_ids:
                    continue
                existing_ids.add(sid)
                step = _step(
                    sid, raw.get("kind") or "custom", raw.get("action") or sid,
                    raw.get("why") or "manually added step",
                    raw.get("params") if isinstance(raw.get("params"), dict) else {},
                    raw.get("file") or "", raw.get("line") or 0,
                    max_chars=max_chars, done=bool(raw.get("done")),
                    cap_log=add_cap_log,
                )
                step["verify"] = bool(raw.get("verify"))
                steps.append(step)
            truncated = truncated or bool(add_cap_log)
            registry = dict(registry)
            registry["steps"] = steps
        elif op == "reorder":
            order = _parse_list(params.get("steps_json", "[]"))
            if order is None:
                return _empty_result(op, "steps_json must be a JSON list of ids")
            ids = [_clean(x, 64) for x in order]
            by_id = {s.get("id"): s for s in registry["steps"]}
            ordered = [by_id[i] for i in ids if i in by_id]
            seen = {s.get("id") for s in ordered}
            ordered += [s for s in registry["steps"] if s.get("id") not in seen]
            registry = dict(registry)
            registry["steps"] = ordered
        # op == "list" — no mutation.

    full_steps = registry.get("steps", [])
    if len(full_steps) > max_steps:
        truncated = True
        full_steps = full_steps[:max_steps]
    registry["steps"] = full_steps
    for i, step in enumerate(full_steps, 1):
        step["order"] = i
    steps = full_steps if view_steps is None else view_steps

    done = sum(1 for s in full_steps if s.get("done"))
    remaining = len(full_steps) - done
    next_step = next((s for s in full_steps if not s.get("done")), None)
    nxt = ({ "id": next_step.get("id"), "action": next_step.get("action"),
             "params": next_step.get("params") } if next_step else {})
    risk = registry.get("risk") or "low"
    tgt = registry.get("target") or target
    overview = (f"edit_plan: {len(full_steps)} steps, {remaining} remaining, "
                f"target={tgt or '-'}, risk={risk}")
    verify_params = _verify_params(full_steps, max_chars)

    result = {
        "success": True,
        "op": op,
        "target": tgt,
        "risk": risk,
        "step_count": len(full_steps),
        "done_count": done,
        "remaining": remaining,
        "steps": steps,
        "next": nxt,
        "verify_params": verify_params,
        "hint": hint,
        "overview": overview,
        "truncated": truncated,
        "error": "",
        "past_action_summary": (
            f"edit_plan: target={tgt} steps={done}/{len(full_steps)} "
            f"next={(nxt.get('id') if nxt else '-')}"
            + (" (truncated)" if truncated else "")
        ),
        "steps_state": registry,
    }
    return result


def generate_edit_plan_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")
    state = params.get("steps_state") or result
    if isinstance(state, str):
        state = _parse_obj(state)
    if not isinstance(state, dict):
        state = {}

    steps = [s for s in (state.get("steps") or []) if isinstance(s, dict)]
    done = sum(1 for s in steps if s.get("done"))
    target = state.get("target") or params.get("target") or ""
    risk = state.get("risk") or "low"
    request_lines: list[str] = []
    if target:
        request_lines.append(f"  Target: {target}")

    def success_lines(res: dict):
        lines = [
            f"  Steps: {done}/{len(steps)}  Remaining: {len(steps) - done}  Risk: {risk}"
        ]
        rows = []
        for s in steps:
            mark = "x" if s.get("done") else " "
            rows.append(
                f"[{mark}] {s.get('id', '')} {s.get('action', '')} — {s.get('why', '')}"
            )
        if rows:
            preview, pre_trunc, _, _ = truncate_lines(
                "\n".join(rows), max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS,
            )
            lines.append("")
            lines.extend("  " + line for line in preview.splitlines())
            if pre_trunc:
                lines.append("  ... (rows truncated)")
        else:
            lines.append("  (empty plan)")
        nxt = res.get("next") or {}
        if nxt:
            np = json.dumps(nxt.get("params") or {}, ensure_ascii=False, separators=(",", ":"))
            np, _, _ = truncate_text(np, max_chars=220, marker="...")
            lines.append(f"  Next: {nxt.get('id', '')} -> {np}")
        if res.get("hint"):
            lines.append(f"  Hint: {_clean(res['hint'], 220)}")
        vp = res.get("verify_params") or {}
        if vp.get("paths"):
            lines.append(f"  Verify: {_clean(vp['paths'], 200)}")
        if res.get("truncated"):
            lines.append("  (capped: steps/chars)")
        return lines

    return build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT,
    )


class EditPlanHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_edit_plan_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_edit_plan(params, cfg, self)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items()
                      if not k.startswith("_") and k != "steps_state"}
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "steps_state": result.get("steps_state"),
                    "agent_id": params.get("agent_id", ""),
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"edit_plan failed: {result.get('error', 'unknown error')}"
        return (
            f"edit_plan: target={result.get('target', '')} "
            f"steps={result.get('done_count', 0)}/{result.get('step_count', 0)} "
            f"next={(result.get('next') or {}).get('id', '-')}"
        )
