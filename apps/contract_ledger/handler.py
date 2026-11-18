"""Per-agent tab-state registry of observed app I/O contracts.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
`observe` records {app_id, params, result_json} and derives capped accepts/
produces key lists plus samples; `list`/`get` inspect; `suggest` resolves
{{label.field}} tokens against observed producers and emits ready-to-paste
plan_dryrun / param_bridge params. The registry is stored as a compact JSON
string in this app's own tab and echoed via _update_tabs (issue #115: no global).
No I/O, no execution, no mutation of another tab.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_RECORDS = 30
_HARD_MAX_RECORDS = 80
_DEFAULT_MAX_KEYS = 24
_HARD_MAX_KEYS = 60
_DEFAULT_MAX_ROWS = 20
_HARD_MAX_ROWS = 80
_DEFAULT_MAX_CHARS = 400
_HARD_MAX_CHARS = 2000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("observe", "list", "get", "suggest", "forget", "clear")
_TOKEN_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BRIDGE_TYPES = {
    "string": "str", "integer": "int", "number": "float", "boolean": "bool",
    "list": "list", "object": "json", "null": "str",
}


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


def _capped_value(value, max_chars: int):
    """Return (JSON-safe char-capped sample, was_truncated)."""
    if value is None or isinstance(value, bool):
        return value, False
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            return _clean_str(str(value), max_chars), True
        return value, False
    if isinstance(value, str):
        text = value.replace("\r\n", "\n").replace("\r", "\n")
        out, was, _ = truncate_text(text, max_chars=max_chars, marker="...")
        return out, was or out != text
    return _json_line(value, max_chars), True


def _infer_type(value) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "object"
    return "null"


def _merge_unique(existing, incoming, max_keys):
    out = list(existing)
    for key in incoming:
        if key not in out:
            out.append(key)
        if len(out) >= max_keys:
            break
    truncated = len(out) >= max_keys and any(k not in out for k in incoming)
    return out[:max_keys], truncated


def _seed_registry(value) -> dict:
    """Parse an observations_state seed into an app_id -> record mapping."""
    if isinstance(value, str):
        if not value.strip():
            return {}
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return {}
    if isinstance(value, dict):
        if "records" in value:
            value = value["records"]
        elif value and all(isinstance(v, dict) for v in value.values()):
            value = list(value.values())
        else:
            value = []
    if not isinstance(value, list):
        return {}
    out = {}
    for item in value[:_HARD_MAX_RECORDS]:
        if not isinstance(item, dict):
            continue
        app_id = _clean_str(item.get("app_id"), 64)
        if not app_id:
            continue
        out[app_id] = {
            "app_id": app_id,
            "labels": [str(x) for x in (item.get("labels") or [])][:_HARD_MAX_KEYS],
            "accepts": [str(x) for x in (item.get("accepts") or [])][:_HARD_MAX_KEYS],
            "produces": [str(x) for x in (item.get("produces") or [])][:_HARD_MAX_KEYS],
            "samples": item.get("samples") if isinstance(item.get("samples"), dict) else {},
            "types": item.get("types") if isinstance(item.get("types"), dict) else {},
        }
    return out


def _state_str(registry: dict) -> str:
    return _json_line({"records": list(registry.values())}, 12000)


def _derive(obj: dict, deep: bool, max_keys: int, max_chars: int):
    """Return (keys, samples, types, truncated) for a parsed JSON object."""
    keys, samples, types = [], {}, {}
    truncated = len(obj) > max_keys
    for key in list(obj)[:max_keys]:
        name = _clean_str(key, 64)
        if not name:
            truncated = True
            continue
        value = obj[key]
        sample, was = _capped_value(value, max_chars)
        truncated = truncated or was
        if name not in keys:
            keys.append(name)
        samples[name] = sample
        types[name] = _infer_type(value)
        if deep and isinstance(value, dict):
            for sub_key, sub_value in list(value.items())[:max_keys]:
                sub_name = _clean_str(sub_key, 64)
                if not sub_name:
                    truncated = True
                    continue
                full = f"{name}.{sub_name}"
                sub_sample, sub_was = _capped_value(sub_value, max_chars)
                truncated = truncated or sub_was
                if full not in keys:
                    keys.append(full)
                samples[full] = sub_sample
                types[full] = _infer_type(sub_value)
    return keys[:max_keys], samples, types, truncated


def _token_parts(raw: str):
    """Yield (token, label, field) from a comma-separated token string."""
    for piece in str(raw or "").split(","):
        token = piece.strip()
        if not token:
            continue
        match = _TOKEN_RE.search(token)
        core = match.group(1) if match else token
        if "." not in core:
            continue
        label, field = core.split(".", 1)
        label, field = label.strip(), field.strip()
        if label and field:
            yield token, label, field


def execute_contract_ledger(
    *,
    observations_state=None,
    op="list",
    app_id="",
    label="",
    params=None,
    result_json=None,
    deep=False,
    tokens="",
    max_records=_DEFAULT_MAX_RECORDS,
    max_keys=_DEFAULT_MAX_KEYS,
    max_rows=_DEFAULT_MAX_ROWS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_records = _clamp_int(max_records, _DEFAULT_MAX_RECORDS, 1, _HARD_MAX_RECORDS)
    max_keys = _clamp_int(max_keys, _DEFAULT_MAX_KEYS, 1, _HARD_MAX_KEYS)
    max_rows = _clamp_int(max_rows, _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    invalid_op = op not in _VALID_OPS
    op = op if not invalid_op else "list"
    app_id = _clean_str(app_id, 64)
    label = _clean_str(label, 80)
    deep = bool(deep)
    agent_id = _clean_str(agent_id, 64)
    registry = _seed_registry(observations_state) if observations_state else {}
    truncated = False
    deadline = time.monotonic() + timeout_seconds

    def done(ok, err="", *, records=None, suggestions=None, unresolved=None,
             dryrun=None, bridge=None):
        result = {
            "success": ok,
            "op": op,
            "record_count": len(registry),
            "app_count": len({r.get("app_id") for r in registry.values()}),
            "records": records or [],
            "suggestions": suggestions or [],
            "unresolved": unresolved or [],
            "dryrun_params": dryrun or {},
            "bridge_params": bridge or {},
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "observations_state": _state_str(registry),
            "past_action_summary": (
                f"contract_ledger: {op} apps={len(registry)} "
                f"suggested={len(suggestions or [])} unresolved={len(unresolved or [])}"
            ) if ok else f"contract_ledger failed: {err}",
        }
        return result

    def rows(source):
        return [{
            "app_id": r.get("app_id", ""),
            "labels": list(r.get("labels", []))[:max_keys],
            "accepts": list(r.get("accepts", []))[:max_keys],
            "produces": list(r.get("produces", []))[:max_keys],
        } for r in source[:max_rows]]

    if invalid_op:
        return done(False, "Unknown op; use observe|list|get|suggest|forget|clear.")

    if op == "clear":
        registry = {}
        return done(True)

    if op in ("list", "get"):
        if op == "get" and app_id:
            source = [r for r in registry.values() if r.get("app_id") == app_id]
        else:
            source = list(registry.values())
        if len(source) > max_rows:
            truncated = True
        return done(True, records=rows(source))

    if op == "forget":
        if not app_id:
            return done(False, "op=forget requires a non-empty 'app_id'.")
        if app_id in registry:
            registry.pop(app_id, None)
        return done(True)

    if op == "observe":
        if not app_id:
            return done(False, "op=observe requires a non-empty 'app_id'.")
        parsed_params = _parse_obj(params)
        parsed_result = _parse_obj(result_json)
        if parsed_params is None:
            return done(False, "params must be a JSON object.")
        if parsed_result is None:
            return done(False, "result_json must be a JSON object.")
        acc_keys, acc_samples, acc_types, t1 = _derive(parsed_params, deep, max_keys, max_chars)
        prod_keys, prod_samples, prod_types, t2 = _derive(parsed_result, deep, max_keys, max_chars)
        truncated = truncated or t1 or t2
        rec = registry.get(app_id)
        if rec is None:
            rec = {"app_id": app_id, "labels": [], "accepts": [], "produces": [],
                   "samples": {}, "types": {}}
            registry[app_id] = rec
        while len(registry) > max_records:
            truncated = True
            registry.pop(next(iter(registry)))
        use_label = label or app_id
        if use_label not in rec["labels"]:
            rec["labels"].append(use_label)
        if len(rec["labels"]) > max_keys:
            rec["labels"] = rec["labels"][:max_keys]
            truncated = True
        acc, t3 = _merge_unique(rec["accepts"], acc_keys, max_keys)
        prod, t4 = _merge_unique(rec["produces"], prod_keys, max_keys)
        rec["accepts"], rec["produces"] = acc, prod
        truncated = truncated or t3 or t4
        for key, sample in list(acc_samples.items()) + list(prod_samples.items()):
            rec["samples"][key] = sample
        for key, kind in list(acc_types.items()) + list(prod_types.items()):
            rec["types"][key] = kind
        for bucket in ("samples", "types"):
            if len(rec[bucket]) > max_keys * 2:
                keep = set(rec["accepts"]) | set(rec["produces"])
                rec[bucket] = {k: v for k, v in rec[bucket].items() if k in keep}
        return done(True)

    # op == "suggest"
    suggestions, unresolved = [], []
    resolved_samples = {}
    resolved_types = {}
    first = None
    seen = set()
    for token, lab, field in _token_parts(tokens):
        if time.monotonic() > deadline:
            truncated = True
            break
        if token in seen:
            continue
        seen.add(token)
        hit = None
        for rec in registry.values():
            if lab not in rec.get("labels", []):
                continue
            if field not in rec.get("produces", []):
                continue
            hit = rec
            break
        if hit is None:
            unresolved.append(token)
            continue
        sample = hit.get("samples", {}).get(field)
        kind = hit.get("types", {}).get(field) or _infer_type(sample)
        suggestions.append({
            "token": token,
            "app_id": hit.get("app_id", ""),
            "label": lab,
            "key": field,
            "sample": sample,
        })
        resolved_samples.setdefault(lab, {})[field] = sample
        resolved_types.setdefault(lab, {})[field] = kind
        if first is None:
            first = (hit, field, sample, kind)
        if len(suggestions) >= max_rows:
            truncated = True
            break
    if len(unresolved) > max_rows:
        truncated = True
        unresolved = unresolved[:max_rows]

    dryrun = {}
    bridge = {}
    if suggestions:
        dryrun = {
            "samples_json": _json_line(resolved_samples, max_chars * 20),
            "produces_json": _json_line(resolved_types, max_chars * 20),
        }
        rec, field, sample, kind = first
        source = sample if isinstance(sample, dict) else {field: sample}
        bridge = {
            "source_json": _json_line(source, max_chars * 20),
            "mapping_json": _json_line([{
                "target": field,
                "source_path": field,
                "type": _BRIDGE_TYPES.get(kind, "str"),
            }], max_chars * 20),
        }
    return done(True, suggestions=suggestions, unresolved=unresolved,
                dryrun=dryrun, bridge=bridge)


def generate_contract_ledger_interface(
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
        lines = [
            f"  Apps: {r.get('app_count', 0)}  Records: {r.get('record_count', 0)}  "
            f"Suggested: {len(r.get('suggestions', []))}  Unresolved: {len(r.get('unresolved', []))}",
        ]
        for row in r.get("records", [])[:12]:
            if not isinstance(row, dict):
                continue
            lines.append(
                f"  {row.get('app_id')}: accepts[{','.join(row.get('accepts', []))}] "
                f"produces[{','.join(row.get('produces', []))}]"
            )
        for row in r.get("suggestions", [])[:12]:
            if not isinstance(row, dict):
                continue
            lines.append(f"  {row.get('token')} -> {row.get('app_id')}.{row.get('label')}.{row.get('key')}")
        if r.get("unresolved"):
            lines.append(f"  Unresolved: {', '.join(str(t) for t in r['unresolved'][:8])}")
        if r.get("dryrun_params"):
            lines.append(f"  Dryrun: {_json_line(r['dryrun_params'], 400)}")
        if r.get("bridge_params"):
            lines.append(f"  Bridge: {_json_line(r['bridge_params'], 400)}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "contract_ledger",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"op":"observe","app_id":"fetch_url","label":"page","params":"{\\"url\\":\\"https://example.com\\"}","result_json":"{\\"success\\":true,\\"status\\":200,\\"body\\":\\"hello\\"}"}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class ContractLedgerHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_contract_ledger_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "contract_ledger") or {}
            except Exception:
                config = {}

        state = params.get("observations_state")
        if not isinstance(state, (dict, str)):
            state = None
            for tab in _live_tabs(ctx, agent_id):
                if tab.get("app_id") == "contract_ledger" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("observations_state")
                    if isinstance(candidate, (dict, str)):
                        state = candidate
                        break

        result = execute_contract_ledger(
            observations_state=state,
            op=params.get("op", "list") or "list",
            app_id=params.get("app_id", "") or "",
            label=params.get("label", "") or "",
            params=params.get("params"),
            result_json=params.get("result_json"),
            deep=params.get("deep", False),
            tokens=params.get("tokens", "") or "",
            max_records=params.get("max_records", config.get("max_records", _DEFAULT_MAX_RECORDS)),
            max_keys=params.get("max_keys", config.get("max_keys", _DEFAULT_MAX_KEYS)),
            max_rows=params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
            max_chars=params.get("max_chars", _DEFAULT_MAX_CHARS),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "observations_state"
            }
            result["_update_tabs"] = [{
                "app_id": "contract_ledger",
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "observations_state": result.get("observations_state", ""),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "contract_ledger ran"
        return f"contract_ledger failed: {result.get('error', 'unknown error')}"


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
