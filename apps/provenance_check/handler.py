"""Offline, deterministic echo-chamber / citation-lineage detection held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. The last
analysis pass (capped claim groups + echoes + unresolved + ready-to-paste
hand-off) is echoed to this app's own tab via _update_tabs under the same
_tab_label so it survives the per-turn context rebuild (the
source_diversity/grounding_check tab-authoritative pattern — issue #115; the
module-local _STATE map is a fallback only). No filesystem, network or shell
I/O and no code execution: URLs are parsed with urllib.parse for display only,
never fetched.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from typing import Optional
from urllib.parse import urlparse

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "provenance_check"
_OPS = {"analyze", "clear"}

_DEFAULT_MAX_SOURCES = 40
_HARD_MAX_SOURCES = 100
_DEFAULT_MAX_EDGES = 120
_HARD_MAX_EDGES = 300
_DEFAULT_MAX_CLAIMS = 16
_HARD_MAX_CLAIMS = 50
_DEFAULT_MAX_ROWS = 20
_HARD_MAX_ROWS = 80
_DEFAULT_MAX_CHARS = 240
_HARD_MAX_CHARS = 1000
_DEFAULT_THRESHOLD = 0.6

_INPUT_SOURCES_CAP = 200      # hard cap on JSON list length before slicing
_INPUT_EDGES_CAP = 400
_ID_CAP = 80
_CLAIM_CAP = 200
_FIELD_CAP = 80
_MAX_DEPTH = 32
_MAX_CITES = 12

_GROUP_LINES = 10
_ECHO_LINES = 6
_UNRESOLVED_LINES = 4
_INTERFACE_LINES = 50

_FOLD_RE = re.compile(r"[^a-z0-9]+")

# Fallback only; tab state (sources_state param) is authoritative.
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
    """Return (capped single-line text, was_truncated).

    Local stand-in until gate lands apps._lib.output.cap_field_ex (issue #142).
    """
    if value is None:
        return "", False
    text = " ".join(str(value).split())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, tr


def _cap(value, max_chars: int) -> str:
    return _cap_ex(value, max_chars)[0]


def _parse_threshold(value) -> Optional[float]:
    """Return an echo threshold in [0, 1], or None on bad/out-of-range input."""
    if value in (None, ""):
        return _DEFAULT_THRESHOLD
    try:
        t = float(value)
    except (TypeError, ValueError):
        return None
    if t != t or t < 0.0 or t > 1.0:  # NaN guard + range
        return None
    return t


def _fold_claim(raw) -> str:
    return _FOLD_RE.sub(" ", str(raw or "").lower()).strip()


def _parse_sources(params: dict, max_sources: int, max_chars: int,
                   claim_key: str, origin_field: str):
    """Return (sources, error, truncated)."""
    raw = params.get("sources_json")
    if raw in (None, ""):
        return None, "sources_json must be a JSON array of sources", False
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return None, "sources_json must be a valid JSON array", False
    if not isinstance(data, list):
        return None, "sources_json must be a JSON array", False
    if len(data) > _INPUT_SOURCES_CAP:
        return None, f"sources_json has {len(data)} sources (max {_INPUT_SOURCES_CAP})", False

    sources = []
    seen = set()
    for idx, item in enumerate(data[:max_sources]):
        if not isinstance(item, dict):
            return None, f"source #{idx + 1} must be an object", False
        raw_id = item.get("id")
        if raw_id in (None, ""):
            return None, f"source #{idx + 1} is missing id", False
        sid = _cap(raw_id, _ID_CAP)
        if not sid:
            return None, f"source #{idx + 1} has an empty id", False
        if sid in seen:
            continue
        seen.add(sid)
        url = _cap(item.get("url"), max_chars) if item.get("url") else ""
        host = ""
        if url:
            try:
                host = _cap(urlparse(url).hostname or "", _FIELD_CAP)
            except Exception:
                host = ""
        cites = []
        cites_raw = item.get("cites")
        if isinstance(cites_raw, str):
            c = _cap(cites_raw, _ID_CAP)
            if c:
                cites.append(c)
        elif isinstance(cites_raw, list):
            for c_raw in cites_raw[:_MAX_CITES]:
                c = _cap(c_raw, _ID_CAP)
                if c:
                    cites.append(c)
        sources.append({
            "idx": idx,
            "id": sid,
            "url": url,
            "host": host,
            "claim": _cap(item.get(claim_key), _CLAIM_CAP),
            "origin": _cap(item.get(origin_field), _ID_CAP),
            "cites": cites,
        })
    if not sources:
        return None, "sources_json must contain at least one source", False
    return sources, "", len(data) > max_sources


def _parse_edges(params: dict, max_edges: int):
    """Return (edges, error, truncated)."""
    raw = params.get("edges_json", "[]")
    if raw in (None, ""):
        return [], "", False
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return None, "edges_json must be a valid JSON array", False
    if not isinstance(data, list):
        return None, "edges_json must be a JSON array", False
    if len(data) > _INPUT_EDGES_CAP:
        return None, f"edges_json has {len(data)} edges (max {_INPUT_EDGES_CAP})", False
    edges = []
    for idx, item in enumerate(data[:max_edges]):
        if not isinstance(item, dict):
            return None, f"edge #{idx + 1} must be an object", False
        src = _cap(item.get("from"), _ID_CAP)
        dst = _cap(item.get("to"), _ID_CAP)
        if not src or not dst:
            return None, f"edge #{idx + 1} needs from and to", False
        edges.append((src, dst))
    return edges, "", len(data) > max_edges


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "source_count": 0, "edge_count": 0, "claim_count": 0,
        "echo_count": 0, "independent_count": 0, "clean": True,
        "groups": [], "echoes": [], "unresolved": [],
        "verdict_params": {}, "diversity_hint": "", "truncated": False,
    }


def execute_provenance_check(params: dict, config: dict, state: dict):
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}

    max_sources = _clamp_int(
        params.get("max_sources", config.get("max_sources", _DEFAULT_MAX_SOURCES)),
        _DEFAULT_MAX_SOURCES, 1, _HARD_MAX_SOURCES,
    )
    max_edges = _clamp_int(
        params.get("max_edges", _DEFAULT_MAX_EDGES),
        _DEFAULT_MAX_EDGES, 1, _HARD_MAX_EDGES,
    )
    max_claims = _clamp_int(
        params.get("max_claims", config.get("max_claims", _DEFAULT_MAX_CLAIMS)),
        _DEFAULT_MAX_CLAIMS, 1, _HARD_MAX_CLAIMS,
    )
    max_rows = _clamp_int(
        params.get("max_rows", _DEFAULT_MAX_ROWS),
        _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS,
    )
    max_chars = _clamp_int(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )

    op = str(params.get("op") or "analyze").strip().lower()
    error = ""
    if op not in _OPS:
        error = f"Unknown op: {op}"

    if not error and op == "clear":
        empty = _empty_state()
        return {
            "success": True, "op": "clear", "source_count": 0, "edge_count": 0,
            "claim_count": 0, "echo_count": 0, "independent_count": 0,
            "clean": True, "groups": [], "echoes": [], "unresolved": [],
            "verdict_params": {}, "diversity_hint": "", "truncated": False,
            "past_action_summary": "provenance_check: cleared", "_state": empty,
        }

    threshold = None
    if not error:
        threshold = _parse_threshold(
            params.get("echo_threshold", config.get("echo_threshold", _DEFAULT_THRESHOLD))
        )
        if threshold is None:
            error = "echo_threshold must be a number between 0 and 1"

    claim_key = _cap(params.get("claim_key", "claim"), _FIELD_CAP) or "claim"
    origin_field = _cap(params.get("origin_field", "origin"), _FIELD_CAP) or "origin"

    sources = []
    edges = []
    truncated = False
    if not error:
        sources, src_err, src_tr = _parse_sources(
            params, max_sources, max_chars, claim_key, origin_field
        )
        truncated = truncated or src_tr
        if src_err:
            error = src_err
    if not error:
        edges, edge_err, edge_tr = _parse_edges(params, max_edges)
        truncated = truncated or edge_tr
        if edge_err:
            error = edge_err

    group_rows = []
    echoes = []
    unresolved = []
    verdict_params = {}
    diversity_hint = ""
    claim_count = 0
    echo_count = 0
    independent_count = 0
    clean = True
    members_by_claim: dict[str, list] = {}

    if not error:
        ids = {s["id"] for s in sources}
        # parent map: ordered, primary (origin) first, then cites, then explicit edges
        parents: dict[str, list] = {s["id"]: [] for s in sources}
        for s in sources:
            plist = parents[s["id"]]
            for cand in [s["origin"]] + s["cites"]:
                if cand and cand not in plist:
                    plist.append(cand)
        for src, dst in edges:
            if src in parents and dst not in parents[src]:
                parents[src].append(dst)
        edge_count = sum(len(p) for p in parents.values())

        unresolved_keys = set()

        def note_unresolved(node_id: str, reason: str) -> None:
            key = (node_id, reason)
            if key not in unresolved_keys and len(unresolved_keys) < max_rows:
                unresolved_keys.add(key)
                unresolved.append({
                    "id": _cap(node_id, _ID_CAP),
                    "reason": reason,
                })

        def resolve(sid: str) -> str:
            visited = []
            current = sid
            depth = 0
            while True:
                if current in visited:
                    note_unresolved(current, "cycle")
                    return current
                visited.append(current)
                plist = parents.get(current, [])
                if not plist:
                    return current
                nxt = plist[0]
                if nxt not in ids:
                    note_unresolved(nxt, "dangling")
                    return nxt
                depth += 1
                if depth > _MAX_DEPTH:
                    note_unresolved(current, "depth_cap")
                    return current
                current = nxt

        root = {s["id"]: resolve(s["id"]) for s in sources}

        groups: dict[str, list] = {}
        for s in sources:
            key = _fold_claim(s.get("claim"))
            if not key:
                key = "(no claim)"
            groups.setdefault(key, []).append(s)
        if len(groups) > max_claims:
            truncated = True

        for key, members in list(groups.items())[:max_claims]:
            counts = Counter(root[m["id"]] for m in members)
            n = len(members)
            dominant_root, dominant_count = counts.most_common(1)[0]
            roots = list(counts.keys())
            independent_roots = len(roots)
            echo_factor = round(dominant_count / n, 4)
            flag = "echo" if n >= 2 and echo_factor >= threshold else "ok"
            display = _cap(members[0]["claim"] or key, _CLAIM_CAP)
            group_rows.append({
                "claim": display,
                "sources": n,
                "roots": roots[:max_rows],
                "independent_roots": independent_roots,
                "echo_factor": echo_factor,
                "flag": flag,
            })
            members_by_claim[display] = members
            if flag == "echo":
                reason = "single_origin" if independent_roots == 1 else "dominant_origin"
                echoes.append({
                    "claim": display,
                    "origin": _cap(dominant_root, _ID_CAP),
                    "echo_factor": echo_factor,
                    "reason": reason,
                })

        claim_count = len(group_rows)
        independent_count = sum(1 for g in group_rows if g["independent_roots"] >= 2)
        echoes.sort(key=lambda e: (-e["echo_factor"], e["claim"]))
        echo_count = len(echoes)
        clean = echo_count == 0

        if len(group_rows) > max_rows:
            group_rows = group_rows[:max_rows]
            truncated = True
        if len(echoes) > max_rows:
            echoes = echoes[:max_rows]
            truncated = True
        if len(unresolved) > max_rows:
            unresolved = unresolved[:max_rows]
            truncated = True

        if echoes and not clean:
            top = echoes[0]
            claim_display = top["claim"]
            members = members_by_claim.get(claim_display, [])
            rep_by_root: dict[str, dict] = {}
            for m in members:
                r = root[m["id"]]
                rep_by_root.setdefault(r, m)
            reps = list(rep_by_root.values())[:max_rows]
            evidence = []
            for rep in reps:
                src_label = rep["host"] or rep["id"]
                evidence.append({
                    "text": _cap(
                        f"{rep['claim'] or claim_display} [{src_label}]", max_chars
                    ),
                    "source": _cap(src_label, _FIELD_CAP),
                    "stance": "supports",
                    "confidence": 0.5,
                })
            verdict_params = {
                "op": "set",
                "name": _cap(claim_display, _CLAIM_CAP),
                "claim": _cap(claim_display, max_chars),
                "evidence": evidence,
                "sources_json": evidence,
            }
            diversity_hint = _cap(
                f"source_diversity: audit origin {top['origin']} "
                f"(dominant root for claim {claim_display})",
                max_chars,
            )

        result = {
            "success": True, "op": "analyze", "source_count": len(sources),
            "edge_count": edge_count, "claim_count": claim_count,
            "echo_count": echo_count, "independent_count": independent_count,
            "clean": clean, "groups": group_rows, "echoes": echoes,
            "unresolved": unresolved, "verdict_params": verdict_params,
            "diversity_hint": diversity_hint, "truncated": bool(truncated),
            "past_action_summary": (
                f"provenance_check: echoes={echo_count} "
                f"clean={'yes' if clean else 'no'} claims={claim_count}"
            ),
        }
        result["_state"] = {
            "has_executed": True, "last_op": "analyze", "last_error": "",
            "source_count": len(sources), "edge_count": edge_count,
            "claim_count": claim_count, "echo_count": echo_count,
            "independent_count": independent_count, "clean": clean,
            "groups": group_rows, "echoes": echoes, "unresolved": unresolved,
            "verdict_params": verdict_params, "diversity_hint": diversity_hint,
            "truncated": bool(truncated),
        }
        return result

    summary = f"provenance_check failed: {error}" if error else "provenance_check: analyze"
    failed_state = _empty_state()
    failed_state.update({
        "has_executed": True, "last_op": op, "last_error": error,
        "truncated": bool(truncated),
    })
    return {
        "success": False, "op": op, "source_count": 0, "edge_count": 0,
        "claim_count": 0, "echo_count": 0, "independent_count": 0,
        "clean": True, "groups": [], "echoes": [], "unresolved": [],
        "verdict_params": {}, "diversity_hint": "", "truncated": bool(truncated),
        "error": error, "past_action_summary": summary, "_state": failed_state,
    }


def generate_provenance_check_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = params.get("sources_state") if isinstance(params.get("sources_state"), dict) else {}
    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    groups = state.get("groups") if isinstance(state.get("groups"), list) else []
    echoes = state.get("echoes") if isinstance(state.get("echoes"), list) else []
    unresolved = state.get("unresolved") if isinstance(state.get("unresolved"), list) else []
    verdict = state.get("verdict_params") if isinstance(state.get("verdict_params"), dict) else {}
    hint = _cap(state.get("diversity_hint"), 300)
    source_count = state.get("source_count", 0)
    claim_count = state.get("claim_count", 0)
    independent_count = state.get("independent_count", 0)
    echo_count = state.get("echo_count", 0)
    clean = bool(state.get("clean", True))
    truncated = bool(state.get("truncated"))

    result = None
    if has_executed:
        result = {
            "success": not last_error, "error": last_error,
            "source_count": source_count, "claim_count": claim_count,
            "independent_count": independent_count, "echo_count": echo_count,
            "clean": clean, "groups": groups, "echoes": echoes,
            "unresolved": unresolved, "verdict_params": verdict,
            "diversity_hint": hint,
        }

    request_lines = [
        f"  Sources: {source_count}  Claims: {claim_count}  "
        f"Independent: {independent_count}  Echoes: {echo_count}  "
        f"Clean: {'yes' if clean else 'no'}",
    ]
    if truncated:
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(res: dict):
        lines = ["  Groups:"]
        for g in res["groups"][:_GROUP_LINES]:
            lines.append(
                f"    - {g.get('claim', '')}: {g.get('sources', 0)} sources / "
                f"{g.get('independent_roots', 0)} roots "
                f"echo_factor={g.get('echo_factor', 0)} flag={g.get('flag', '')}"
            )
        if res.get("echoes"):
            lines.append("  Echoes:")
            for e in res["echoes"][:_ECHO_LINES]:
                lines.append(
                    f"    - {e.get('claim', '')} <- {e.get('origin', '')} "
                    f"(factor={e.get('echo_factor', 0)}, {e.get('reason', '')})"
                )
        else:
            lines.append("  Echoes: none")
        if res.get("unresolved"):
            lines.append("  Unresolved:")
            for u in res["unresolved"][:_UNRESOLVED_LINES]:
                lines.append(f"    - {u.get('id', '')}: {u.get('reason', '')}")
        if res.get("verdict_params"):
            vp = res["verdict_params"]
            lines.append(
                f"  Verdict: {vp.get('name', '')} | "
                f"evidence={len(vp.get('evidence', []))} "
                "(use verdict_params from execute for claim_verdict)"
            )
        if res.get("diversity_hint"):
            lines.append(f"  Diversity: {res['diversity_hint']}")
        return lines

    rendered = build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines,
        'Not executed yet. Execute with {"sources_json":'
        '"[{\\"id\\":\\"wire1\\",\\"claim\\":\\"X failed\\"},'
        '{\\"id\\":\\"blog2\\",\\"cites\\":\\"wire1\\",\\"claim\\":\\"X failed\\"},'
        '{\\"id\\":\\"report3\\",\\"origin\\":\\"agency\\",\\"claim\\":\\"X failed\\"}]"}.',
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
        if isinstance(params, dict) and isinstance(params.get("sources_state"), dict):
            return params["sources_state"]
    return {}


class ProvenanceCheckHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_provenance_check_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("sources_state")
        if not isinstance(state, dict) or not state:
            state = _tab_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
        if not state:
            state = _STATE.get(key, {})

        result = execute_provenance_check(params, config=config, state=state)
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
                    "sources_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"provenance_check: {result.get('op', 'analyze')}"
        )
