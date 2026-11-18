"""Offline, deterministic numeric-evidence reconciliation held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. The last
reconciliation pass (capped metric rows + conflicts + ready-to-paste hand-off)
is echoed to this app's own tab via _update_tabs under the same _tab_label so
it survives the per-turn context rebuild (the source_diversity/grounding_check
tab-authoritative pattern — issue #115; the module-local _STATE map is a
fallback only). No filesystem, network or shell I/O and no code execution:
URLs are parsed with urllib.parse for display only, never fetched.
"""
from __future__ import annotations

import json
import math
import re
from datetime import date
from typing import Optional
from urllib.parse import urlparse

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "metric_reconcile"
_OPS = {"reconcile", "clear"}

_DEFAULT_MAX_OBS = 80
_HARD_MAX_OBS = 200
_DEFAULT_MAX_METRICS = 24
_HARD_MAX_METRICS = 50
_DEFAULT_MAX_ROWS = 20
_HARD_MAX_ROWS = 80
_DEFAULT_MAX_CHARS = 240
_HARD_MAX_CHARS = 1000
_DEFAULT_TOLERANCE = 0.02

_INPUT_OBS_CAP = 400        # hard cap on JSON list length before slicing
_NAME_CAP = 120
_FIELD_CAP = 80
_EPS = 1e-9
_MAX_SPREAD = 1e6

_METRIC_LINES = 8           # metric rows shown in the interface
_CONFLICT_LINES = 6         # conflict rows shown in the interface
_INTERFACE_LINES = 50

_FOLD_RE = re.compile(r"[^a-z0-9]+")
_YEAR_RE = re.compile(r"^(19|20)\d{2}$")

# Fallback only; tab state (reconcile_state param) is authoritative.
_STATE: dict[str, dict] = {}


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


def _parse_tolerance(value) -> Optional[float]:
    """Return a tolerance in [0, 1], or None on bad/out-of-range input."""
    if value in (None, ""):
        return _DEFAULT_TOLERANCE
    try:
        t = float(value)
    except (TypeError, ValueError):
        return None
    if t != t or t < 0.0 or t > 1.0:  # NaN guard + range
        return None
    return t


def _fold_metric(raw) -> str:
    s = _FOLD_RE.sub(" ", str(raw or "").lower()).strip()
    return s


def _parse_aliases(raw, max_chars: int):
    """Return a folded-alias -> folded-canonical map, or (None, error)."""
    if raw in (None, "", "{}"):
        return {}, ""
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return None, "aliases_json must be a valid JSON object"
    if not isinstance(data, dict):
        return None, "aliases_json must be a JSON object"
    out = {}
    for k, v in data.items():
        fk, fv = _fold_metric(k), _fold_metric(v)
        if fk and fv:
            out[fk] = fv
    return out, ""


def _parse_confidence(raw) -> float:
    if raw in (None, ""):
        return 0.5
    try:
        c = float(raw)
    except (TypeError, ValueError):
        return 0.5
    if c != c or c < 0.0 or c > 1.0:
        return 0.5
    return round(c, 4)


def _parse_value(raw, raw_unit, max_chars: int):
    """Return (value, unit, error). Handles commas, trailing % and k/K."""
    unit = _cap(raw_unit, _FIELD_CAP) if raw_unit not in (None, "") else ""
    if isinstance(raw, bool):
        return None, unit, "value must be a number"
    if raw is None:
        return None, unit, "value is required"
    suffix = ""
    if isinstance(raw, (int, float)):
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return None, unit, "value is not numeric"
    elif isinstance(raw, str):
        s = raw.strip().replace(",", "")
        if s.endswith("%"):
            suffix = "%"
            s = s[:-1].strip()
        mult = 1.0
        if s and s[-1] in "kK":
            mult = 1000.0
            s = s[:-1].strip()
        try:
            value = float(s) * mult
        except (TypeError, ValueError):
            return None, unit, f"value {raw!r} is not numeric"
    else:
        return None, unit, "value must be a number"
    if not math.isfinite(value):
        return None, unit, "value must be finite"
    if suffix == "%" and not unit:
        unit = "%"
    return value, unit, ""


def _parse_date(raw):
    """Return a date for ISO YYYY-MM-DD / bare YYYY, else None."""
    if raw in (None, ""):
        return None
    s = str(raw).strip()
    try:
        return date.fromisoformat(s[:10])
    except (ValueError, TypeError):
        pass
    if _YEAR_RE.match(s):
        try:
            return date(int(s), 1, 1)
        except ValueError:
            return None
    return None


def _fmt_number(value: float) -> str:
    if abs(value - round(value)) < _EPS:
        return str(int(round(value)))
    return f"{value:.4g}"


def _fmt_value(entry: dict) -> str:
    num = _fmt_number(entry["value"])
    return f"{num} {entry['unit']}".strip()


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "observation_count": 0, "metric_count": 0, "resolved_count": 0,
        "conflict_count": 0, "clean": True, "metrics": [], "conflicts": [],
        "verdict_params": {}, "compare_hint": "", "truncated": False,
    }


def _parse_observations(params: dict, state: dict, max_obs: int,
                        aliases: dict, max_chars: int):
    """Return (normalized observations, error, truncated)."""
    raw = params.get("observations_json")
    if raw in (None, ""):
        return [], "observations_json must be a JSON array of observations", False
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return None, "observations_json must be a valid JSON array", False
    if not isinstance(data, list):
        return None, "observations_json must be a JSON array", False
    if len(data) > _INPUT_OBS_CAP:
        return None, f"observations_json has {len(data)} observations (max {_INPUT_OBS_CAP})", False
    observations = []
    for idx, item in enumerate(data[:max_obs]):
        if not isinstance(item, dict):
            return None, f"observation #{idx + 1} must be an object", False
        metric_raw = item.get("metric")
        if metric_raw in (None, ""):
            return None, f"observation #{idx + 1} is missing metric", False
        value, unit, verr = _parse_value(item.get("value"), item.get("unit"), max_chars)
        if verr:
            return None, f"observation #{idx + 1}: {verr}", False
        folded = _fold_metric(metric_raw)
        if not folded:
            return None, f"observation #{idx + 1} has an empty metric name", False
        key = aliases.get(folded, folded)
        canonical = next((v for a, v in aliases.items() if a == folded), None)
        display = _cap(canonical or str(metric_raw), _FIELD_CAP)
        d = _parse_date(item.get("date"))
        url = _cap(item.get("url"), max_chars)
        source = _cap(item.get("source"), max_chars)
        if not source and url:
            try:
                source = _cap(urlparse(url).hostname or url, _FIELD_CAP)
            except Exception:
                source = _cap(url, _FIELD_CAP)
        observations.append({
            "idx": idx, "key": key, "display": display, "value": value,
            "unit": unit, "date": d, "date_str": d.isoformat() if d else "",
            "source": source or "unknown", "url": url,
            "method": _cap(item.get("method"), _FIELD_CAP),
            "confidence": _parse_confidence(item.get("confidence")),
        })
    if not observations:
        return None, "observations_json must contain at least one observation", False
    return observations, "", len(data) > max_obs


def execute_metric_reconcile(params: dict, config: dict, state: dict):
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}

    max_obs = _clamp_int(
        params.get("max_observations", config.get("max_observations", _DEFAULT_MAX_OBS)),
        _DEFAULT_MAX_OBS, 1, _HARD_MAX_OBS,
    )
    max_metrics = _clamp_int(
        params.get("max_metrics", config.get("max_metrics", _DEFAULT_MAX_METRICS)),
        _DEFAULT_MAX_METRICS, 1, _HARD_MAX_METRICS,
    )
    max_rows = _clamp_int(
        params.get("max_rows", _DEFAULT_MAX_ROWS),
        _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS,
    )
    max_chars = _clamp_int(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )

    op = str(params.get("op") or "reconcile").strip().lower()
    error = ""
    if op not in _OPS:
        error = f"Unknown op: {op}"

    if not error and op == "clear":
        empty = _empty_state()
        return {
            "success": True, "op": "clear", "observation_count": 0,
            "metric_count": 0, "resolved_count": 0, "conflict_count": 0,
            "clean": True, "metrics": [], "conflicts": [],
            "verdict_params": {}, "compare_hint": "", "truncated": False,
            "past_action_summary": "metric_reconcile: cleared", "_state": empty,
        }

    tolerance = None
    if not error:
        tolerance = _parse_tolerance(
            params.get("tolerance", config.get("tolerance", _DEFAULT_TOLERANCE))
        )
        if tolerance is None:
            error = "tolerance must be a number between 0 and 1"

    aliases = None
    if not error:
        aliases, alias_err = _parse_aliases(params.get("aliases_json", "{}"), max_chars)
        if alias_err:
            error = alias_err

    observations = []
    truncated = False
    if not error:
        observations, parse_err, obs_tr = _parse_observations(
            params, state, max_obs, aliases or {}, max_chars
        )
        truncated = truncated or obs_tr
        if parse_err:
            error = parse_err

    metrics = []
    conflicts = []
    metric_count = 0
    resolved_count = 0
    conflict_count = 0
    clean = True
    verdict_params = {}
    compare_hint = ""

    if not error:
        groups: dict[str, list] = {}
        for obs in observations:
            groups.setdefault(obs["key"], []).append(obs)
        if len(groups) > max_metrics:
            truncated = True
        for key, group in list(groups.items())[:max_metrics]:
            ordered = sorted(
                group,
                key=lambda o: (
                    1 if o["date"] is not None else 0,
                    o["date"].toordinal() if o["date"] is not None else 0,
                    o["confidence"], o["idx"],
                ),
                reverse=True,
            )
            current = ordered[0]
            others = ordered[1:]
            eps = max(abs(current["value"]), _EPS)
            agree, dissent = [], []
            for o in others:
                delta = abs(o["value"] - current["value"]) / eps
                (agree if delta <= tolerance else dissent).append(o)
            values = [o["value"] for o in group]
            spread = min((max(values) - min(values)) / eps, _MAX_SPREAD)
            if not dissent:
                resolved = True
            elif current["date"] is None:
                resolved = False
            else:
                resolved = all(
                    o["date"] is not None and o["date"] < current["date"]
                    for o in dissent
                )
            metrics.append({
                "metric": current["display"],
                "current": _fmt_value(current),
                "unit": current["unit"],
                "current_date": current["date_str"],
                "current_source": current["source"],
                "agree": [_fmt_value(o) for o in agree[:max_rows]],
                "dissent": [_fmt_value(o) for o in dissent[:max_rows]],
                "spread": round(spread, 4),
                "resolved": resolved,
            })
            metric_count += 1
            if resolved:
                resolved_count += 1
                continue

            conflict_count += 1
            method_mismatch = any(
                o["method"] and current["method"] and o["method"] != current["method"]
                for o in dissent
            )
            reason = "method_mismatch" if method_mismatch else "recent_dissent"
            conflicts.append({
                "metric": current["display"],
                "current": _fmt_value(current),
                "dissent": [_fmt_value(o) for o in dissent[:max_rows]],
                "reason": _cap(reason, max_chars),
            })
            if len(conflicts) > max_rows:
                conflicts = conflicts[:max_rows]
                truncated = True
        clean = conflict_count == 0
        if conflicts and not clean:
            top = conflicts[0]
            group = groups[
                next(k for k, g in groups.items()
                     if g and g[0]["display"] == top["metric"])
            ] if any(g and g[0]["display"] == top["metric"] for g in groups.values()) else []
            current = max(group, key=lambda o: (
                1 if o["date"] is not None else 0,
                o["date"].toordinal() if o["date"] is not None else 0,
                o["confidence"], o["idx"],
            )) if group else None
            if current is not None:
                eps = max(abs(current["value"]), _EPS)
                agree_set, dissent_set = [], []
                for o in group:
                    if o is current:
                        continue
                    delta = abs(o["value"] - current["value"]) / eps
                    (agree_set if delta <= tolerance else dissent_set).append(o)

                def ev(row, stance):
                    return {
                        "text": _cap(
                            f"{row['display']} = {_fmt_value(row)} "
                            f"({row['date_str'] or 'undated'}, {row['source']})",
                            max_chars,
                        ),
                        "source": row["source"],
                        "stance": stance,
                        "confidence": row["confidence"],
                    }

                evidence = [ev(current, "supports")]
                evidence += [ev(o, "supports") for o in agree_set[:max_rows]]
                evidence += [ev(o, "contradicts") for o in dissent_set[:max_rows]]
                claim = _cap(
                    f"{current['display']} is {_fmt_value(current)} "
                    f"({current['source']}, {current['date_str'] or 'undated'})",
                    max_chars,
                )
                verdict_params = {
                    "op": "set", "name": current["display"], "claim": claim,
                    "evidence": evidence[:max_rows], "sources_json": evidence[:max_rows],
                }
                top_dissent = max(
                    dissent_set,
                    key=lambda o: (
                        1 if o["date"] is not None else 0,
                        o["date"].toordinal() if o["date"] is not None else 0,
                        o["confidence"], o["idx"],
                    ),
                )
                compare_hint = _cap(
                    f"source_compare: compare {current['source']} vs {top_dissent['source']}",
                    max_chars,
                )

        result = {
            "success": True, "op": "reconcile", "observation_count": len(observations),
            "metric_count": metric_count, "resolved_count": resolved_count,
            "conflict_count": conflict_count, "clean": clean, "metrics": metrics,
            "conflicts": conflicts, "verdict_params": verdict_params,
            "compare_hint": compare_hint, "truncated": bool(truncated),
            "past_action_summary": (
                f"metric_reconcile: conflicts={conflict_count} "
                f"clean={'yes' if clean else 'no'} metrics={metric_count}"
            ),
        }
        result["_state"] = {
            "has_executed": True, "last_op": "reconcile", "last_error": "",
            "observation_count": len(observations), "metric_count": metric_count,
            "resolved_count": resolved_count, "conflict_count": conflict_count,
            "clean": clean, "metrics": metrics, "conflicts": conflicts,
            "verdict_params": verdict_params, "compare_hint": compare_hint,
            "truncated": bool(truncated),
        }
        return result

    summary = f"metric_reconcile failed: {error}" if error else "metric_reconcile: reconcile"
    failed_state = _empty_state()
    failed_state.update({
        "has_executed": True, "last_op": op, "last_error": error,
        "truncated": bool(truncated),
    })
    return {
        "success": False, "op": op, "observation_count": 0, "metric_count": 0,
        "resolved_count": 0, "conflict_count": 0, "clean": True,
        "metrics": [], "conflicts": [], "verdict_params": {}, "compare_hint": "",
        "truncated": bool(truncated), "error": error,
        "past_action_summary": summary, "_state": failed_state,
    }


def generate_metric_reconcile_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = params.get("reconcile_state") if isinstance(params.get("reconcile_state"), dict) else {}
    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    metrics = state.get("metrics") if isinstance(state.get("metrics"), list) else []
    conflicts = state.get("conflicts") if isinstance(state.get("conflicts"), list) else []
    verdict = state.get("verdict_params") if isinstance(state.get("verdict_params"), dict) else {}
    compare_hint = _cap(state.get("compare_hint"), 300)
    observation_count = state.get("observation_count", 0)
    metric_count = state.get("metric_count", 0)
    resolved_count = state.get("resolved_count", 0)
    conflict_count = state.get("conflict_count", 0)
    clean = bool(state.get("clean", True))
    truncated = bool(state.get("truncated"))

    result = None
    if has_executed:
        result = {
            "success": not last_error, "error": last_error,
            "observation_count": observation_count, "metric_count": metric_count,
            "resolved_count": resolved_count, "conflict_count": conflict_count,
            "clean": clean, "metrics": metrics, "conflicts": conflicts,
            "verdict_params": verdict, "compare_hint": compare_hint,
        }

    request_lines = [
        f"  Observations: {observation_count}  Metrics: {metric_count}  "
        f"Resolved: {resolved_count}  Conflicts: {conflict_count}  "
        f"Clean: {'yes' if clean else 'no'}",
    ]
    if truncated:
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(res: dict):
        lines = []
        lines.append("  Metrics:")
        for m in res["metrics"][:_METRIC_LINES]:
            lines.append(
                f"    - {m.get('metric', '')}: {m.get('current', '')} "
                f"agree={len(m.get('agree', []))} dissent={len(m.get('dissent', []))} "
                f"resolved={'y' if m.get('resolved') else 'n'}"
            )
        if res.get("conflicts"):
            lines.append("  Conflicts:")
            for c in res["conflicts"][:_CONFLICT_LINES]:
                lines.append(
                    f"    - {c.get('metric', '')}: {c.get('current', '')} vs "
                    f"{', '.join(c.get('dissent', []))} ({c.get('reason', '')})"
                )
        else:
            lines.append("  Conflicts: none")
        if res.get("verdict_params"):
            vp = res["verdict_params"]
            lines.append(
                f"  Verdict: {vp.get('name', '')} | {vp.get('claim', '')} | "
                f"evidence={len(vp.get('evidence', []))} "
                "(use verdict_params from execute for claim_verdict)"
            )
        if res.get("compare_hint"):
            lines.append(f"  Compare: {res['compare_hint']}")
        return lines

    rendered = build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines,
        'Not executed yet. Run execute with {"observations_json": '
        '"[{\\"metric\\":\\"throughput\\",\\"value\\":1050,'
        '\\"date\\":\\"2024-01-10\\",\\"source\\":\\"old-blog\\"},'
        '{\\"metric\\":\\"throughput\\",\\"value\\":1210,'
        '\\"date\\":\\"2025-05-02\\",\\"source\\":\\"vendor-bench\\"}]"}.',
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
        if isinstance(params, dict) and isinstance(params.get("reconcile_state"), dict):
            return params["reconcile_state"]
    return {}


class MetricReconcileHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_metric_reconcile_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("reconcile_state")
        if not isinstance(state, dict) or not state:
            state = _tab_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
        if not state:
            state = _STATE.get(key, {})

        result = execute_metric_reconcile(params, config=config, state=state)
        new_state = result.pop("_state", {})

        # Only adopt returned state when the op succeeded; errors leave the
        # authoritative tab state untouched (clean failure semantics).
        if result.get("success"):
            _STATE[key] = dict(new_state)
        else:
            new_state = dict(state)
            new_state["has_executed"] = True
            new_state["last_error"] = result.get("error", "")

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "reconcile_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"metric_reconcile: {result.get('op', 'reconcile')}"
        )
