"""Unified claim-audit app (evidence_synth SPLIT C fold).

Folds claim_drift / counterevidence_plan / metric_reconcile / metric_recompute
into ONE offline, read-only, tab-state app driven by a `mode` param:
  drift     - cross-turn claim stability + trustworthy (one claim-state fold)
  challenge - confirmation-bias flag + disconfirmation queries
  reconcile - per-metric current values within tolerance
  recompute - statistics from rows vs claimed values (same tolerance comparator)
One tolerance-compare core (`_compare`, cmp=eq|gte|lte) feeds reconcile +
recompute; one normalized claim identity feeds drift + challenge. Last report
echoes to this app's own tab under `audit_state` (op=run|list|clear); module
_STATE is a tab-less fallback. Stdlib only (json/math/re/statistics/datetime/
urllib.parse); no execution, writes, network or filesystem I/O.
"""
from __future__ import annotations

import json
import math
import re
import statistics
import unicodedata
from datetime import date
from typing import Optional
from urllib.parse import urlparse

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "claim_audit"
_MODES = ("drift", "challenge", "reconcile", "recompute")
_STATE_KEY = "audit_state"
_INTERFACE_LINES = 50
_HANDOFF = 900
_EPS = 1e-9
_WS = re.compile(r"\s+")
_TOKEN = re.compile(r"[a-z0-9]+")
_NONALNUM = re.compile(r"[^a-z0-9]+")
_STOPWORDS = frozenset("the a an and or of to in on for with is are was were be this that it as by".split())
_EMPTY_HINT = 'Not executed yet. Run execute with {"mode":"drift","claims_json":[...]}.'
_STATE: dict[str, dict] = {}

# ------------------------------ shared helpers ------------------------------
def _cap_ex(v, n):
    if v is None:
        return "", False
    out, tr, _ = truncate_text(" ".join(str(v).split()), max_chars=n, marker="")
    return out, bool(tr)
def _cap(v, n):
    return _cap_ex(v, n)[0]
def _int(v, d, lo, hi):
    try:
        n = int(v)
    except (TypeError, ValueError):
        n = int(d)
    return max(lo, min(hi, n))
#201: local stand-in for gate-owned apps/_lib/params.py::coerce_float (NaN/±inf guard + clamp).
def _float(v, d, lo, hi):
    try:
        f = float(v)
    except (TypeError, ValueError):
        f = float(d)
    if f != f or math.isinf(f):
        f = float(d)
    return max(lo, min(hi, f))
def _as_list(raw):
    if raw in (None, ""):
        return [], ""
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return [], "value must be a valid JSON list"
    return (data, "") if isinstance(data, list) else ([], "value must be a JSON list")
def _as_obj(raw):
    if raw in (None, ""):
        return {}, ""
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return {}, "value must be a valid JSON object"
    return (data, "") if isinstance(data, dict) else ({}, "value must be a JSON object")
#206: local stand-in for gate-owned apps/_lib/output.py::capped_json (JSON dump + char cap + truncation flag).
def _handoff(obj):
    out, tr, _ = truncate_text(json.dumps(obj, ensure_ascii=False), max_chars=_HANDOFF, marker="")
    return out, bool(tr)
def _load_state(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        d, _e = _as_obj(raw)
        return d
    return {}
def _empty_state():
    return {"has_executed": False, "last_mode": "drift", "last_op": "run",
            "last_error": "", "truncated": False, "last": {}, "prior": []}
def _opts(p, config):
    o = _as_obj(p.get("opts_json"))[0]
    o.update(config if isinstance(config, dict) else {})
    return o
# #159 stand-in: gate lands apps/_lib/state.py::row_get; drop local copy.
def _row_get(row, key: str, default=None):
    try:
        return row[key]
    except (TypeError, KeyError, IndexError):
        try:
            return row.get(key, default)
        except AttributeError:
            return default
def _tab_state(ctx, agent_id, tab_label):
    if not agent_id:
        return {}
    # Issue #196: read own tab state via the sanctioned context accessor
    # (AppHandlerContext.list_open_tabs) instead of private _svc raw SQL.
    try:
        rows = ctx.list_open_tabs(agent_id, max_tabs=40) or []
    except Exception:
        rows = []
    for row in (rows or []):
        try:
            aid = str(_row_get(row, "app_id", "") or "")
            label = str(_row_get(row, "tab_label", "") or "")
            raw = _row_get(row, "params", None)
            params = json.loads(raw) if raw else {}
        except Exception:
            continue
        if aid != _APP_ID or (tab_label and label and label != tab_label):
            continue
        if isinstance(params, dict) and isinstance(params.get(_STATE_KEY), dict):
            return params[_STATE_KEY]
    return {}
def _app_config_from(p, handler):
    c = p.get("_app_config")
    if isinstance(c, dict):
        return c
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(p.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}

# ---------- tolerance-compare core (reconcile + recompute) ----------
def _compare(computed, claimed, tol, cmp="eq"):
    """One confirmed/refuted scale with eq|gte|lte; None -> indeterminate."""
    if computed is None:
        return "indeterminate", None, 0.0
    try:
        want = float(claimed)
    except (TypeError, ValueError):
        return "indeterminate", None, 0.0
    eff = max(float(tol or 0.0), _EPS)
    delta = round(computed - want, 6)
    if cmp == "gte":
        ok = computed >= want - eff
    elif cmp == "lte":
        ok = computed <= want + eff
    else:
        ok = abs(computed - want) <= eff
    return ("confirmed" if ok else "refuted"), delta, round(eff, 9)

# ------------------------------ drift mode ------------------------------
_STANCES = {"supported", "refuted", "uncertain"}
_STATUS_ORDER = ("flipped", "escalated", "eroded", "stable", "new", "single")
def _signature(text):
    tokens = [t for t in _TOKEN.findall(_word_fold(text)) if t not in _STOPWORDS][:8]
    return "sig:" + "_".join(sorted(tokens)) if tokens else "sig:_empty"
def _entry_key(item):
    rid = item.get("id")
    if rid not in (None, ""):
        k = _cap(rid, 80)
        if k:
            return "id:" + k
    return _signature(item.get("claim") or item.get("text") or "")
def _decode_snapshots(p, state, max_snaps, max_chars, max_rows):
    raw = p.get("snapshots")
    if raw in (None, ""):
        raw = p.get("claims_json")
    if raw in (None, ""):
        raw = p.get("prior_json")
    data, err = _as_list(raw)
    if err:
        return [], False, "snapshots must be a valid JSON list"
    if not data:
        return [], False, "snapshots must be a non-empty list"
    # Flat list of verdicts -> one current snapshot, prefixed with prior tab snapshot.
    if not any(isinstance(x, dict) and isinstance(x.get("verdicts"), list) for x in data):
        prior = state.get("prior") or []
        data = ([{"label": "prior", "verdicts": prior}] if prior else []) + [{"label": "now", "verdicts": data}]
    truncated = len(data) > max_snaps
    data = data[-max_snaps:]
    snaps = []
    for idx, snap in enumerate(data):
        if not isinstance(snap, dict):
            return [], False, "each snapshot must be an object"
        label = _cap(snap.get("label") or f"s{idx + 1}", max_chars)
        raw_v = snap.get("verdicts") or []
        if not isinstance(raw_v, list):
            return [], False, "snapshot verdicts must be a list"
        truncated = truncated or len(raw_v) > max_rows
        vs = []
        for item in raw_v[-max_rows:]:
            if not isinstance(item, dict):
                return [], False, "each verdict must be an object"
            claim = _cap(item.get("claim") or item.get("text"), max_chars)
            stance = str(item.get("stance") or "").strip().lower()
            if not claim:
                return [], False, "verdict claim is required"
            if stance not in _STANCES:
                return [], False, f"unknown stance {stance!r} (want supported|refuted|uncertain)"
            conf = None
            if item.get("confidence") not in (None, ""):
                try:
                    conf = max(0, min(100, int(item["confidence"])))
                except (TypeError, ValueError):
                    return [], False, "confidence must be an integer 0-100"
            srcs = item.get("sources") or []
            sources = [_cap(s, max_chars) for s in srcs[:12]] if isinstance(srcs, list) else []
            vs.append({"key": _entry_key(item), "claim": claim, "stance": stance,
                       "confidence": conf, "sources": sources})
        snaps.append({"label": label, "verdicts": vs, "index": idx})
    return snaps, truncated, ""
def _run_drift(p, state, caps):
    snaps, tr, err = _decode_snapshots(p, state, caps["max_snaps"], caps["max_chars"], caps["max_rows"])
    if err:
        return None, err, False
    order, history, claims = [], {}, {}
    for snap in snaps:
        seen = set()
        for v in snap["verdicts"]:
            k = v["key"]
            if k not in order:
                if len(order) >= caps["max_claims"]:
                    tr = True
                    continue
                order.append(k)
                history[k] = []
                claims[k] = v["claim"]
            if k in seen:  # duplicate key in one snapshot: keep latest
                history[k][-1] = dict(v, label=snap["label"], index=snap["index"])
                continue
            seen.add(k)
            history[k].append(dict(v, label=snap["label"], index=snap["index"]))
    rows, counts, flipped, contested = [], {k: 0 for k in _STATUS_ORDER}, [], []
    for k in order:
        h = history[k]
        first, last = h[0], h[-1]
        flips = sum(1 for a, b in zip(h, h[1:]) if a["stance"] != b["stance"])
        cd = (last["confidence"] - first["confidence"]) if (
            first["confidence"] is not None and last["confidence"] is not None) else None
        if flips:
            a, b = next((a, b) for a, b in zip(h, h[1:]) if a["stance"] != b["stance"])
            status, reason = "flipped", f"{a['stance']}->{b['stance']} at {b['label']}"
        elif cd is not None and cd <= -caps["threshold"]:
            status, reason = "eroded", f"confidence_delta={cd}"
        elif cd is not None and cd >= caps["threshold"]:
            status, reason = "escalated", f"confidence_delta=+{cd}"
        elif first["index"] == snaps[-1]["index"]:
            status, reason = "new", f"first seen at {first['label']}"
        elif len(h) >= 2:
            status, reason = "stable", f"same stance across {len(h)} snapshots"
        else:
            status, reason = "single", "seen once"
        if len(h) > len({x["label"] for x in h}):
            reason += "; duplicate kept latest"
        counts[status] += 1
        if flips:
            flipped.append(k)
        if first["stance"] != last["stance"] or flips >= 2:
            contested.append(k)
        hrows = [f"{x['label']}:{x['stance']}({x['confidence'] if x['confidence'] is not None else '-'})"
                 for x in h[:caps["max_rows"]]]
        rows.append({"key": k, "claim": claims[k], "status": status,
                     "first_stance": first["stance"], "last_stance": last["stance"],
                     "confidence_delta": cd, "flips": flips, "history": hrows,
                     "reason": _cap(reason, caps["max_chars"])})
    if len(rows) > caps["max_rows"]:
        rows, tr = rows[:caps["max_rows"]], True
    flipped, contested = flipped[:caps["max_rows"]], contested[:caps["max_rows"]]
    latest = snaps[-1]["verdicts"]
    trustworthy = (not flipped and not contested and all(
        v["stance"] != "uncertain" and (v["confidence"] is None or v["confidence"] >= caps["threshold"])
        for v in latest))
    targets = list(dict.fromkeys(flipped + contested))[:caps["max_rows"]]
    refresh = ({"queries": [v["claim"] for v in latest if v["key"] in targets],
                "ops": [{"op": "add_query", "query": v["claim"]} for v in latest if v["key"] in targets]}
               if targets else {"hint": "No flipped or contested claims — nothing to re-search."})
    seed = [{"name": v["key"], "claim": v["claim"], "verdict": v["stance"],
             "citations": [{"source": s, "stance": "supports"} for s in v["sources"][:12]]}
            for v in latest if v["stance"] != "refuted"][:caps["max_rows"]]
    r1, t1 = _handoff(refresh)
    r2, t2 = _handoff({"op": "build", "verdicts": seed, "verdicts_json": json.dumps(seed, ensure_ascii=False)})
    res = {"success": True, "mode": "drift", "snapshot_count": len(snaps), "claim_count": len(rows),
           "claims": rows, "counts": counts, "flipped": flipped, "contested": contested,
           "trustworthy": trustworthy, "rows": rows,
           "verdict": f"trustworthy={'yes' if trustworthy else 'no'}",
           "refresh_params": r1, "seed_params": r2,
           "next_action": "" if trustworthy else "reopen research_loop fetch/plan for flipped/contested claims",
           "truncated": bool(tr or t1 or t2)}
    return res, "", res["truncated"]

# ------------------------------ challenge mode ------------------------------
_STRATEGIES = ("negate_quantifier", "reverse_relation", "limitation_search",
               "counterexample_search", "retraction_search", "alternative_cause", "scope_challenge")
_CONTRA = {"contradicts", "against", "refutes", "negative", "opposed", "con", "-1"}
_QUANT = {"all": "not all", "every": "not every", "always": "not always",
          "never": "at least once", "none": "some", "no": "some"}
_REL = {"increase": "decrease", "increases": "decreases", "improve": "worsen", "improves": "worsens",
        "cause": "does not cause", "causes": "do not cause", "reduce": "increase", "reduces": "increases",
        "decrease": "increase", "decreases": "increases", "worsen": "improve", "worsens": "improves",
        "raise": "lower", "raises": "lowers", "lower": "raise", "lowers": "raises"}
_YEAR = re.compile(r"\b((?:19|20)\d{2})\b")
_QUANT_RE = re.compile(r"\b(all|every|always|never|none|no)\b", re.I)
_REL_RE = re.compile(r"\b(increases?|improves?|causes?|reduces?|decreases?|worsens?|raises?|lowers?)\b", re.I)
_CUE = {"limitation_search": "limitations drawbacks failure cases",
        "counterexample_search": "counterexample exception contrary study",
        "retraction_search": "retracted corrected erratum withdrawn",
        "alternative_cause": "alternative explanation confounder"}
def _qkey(q):
    return _NONALNUM.sub(" ", str(q)).strip().casefold()
# #233: local stand-in for gate-owned apps/_lib/text.py::word_tokens
def _word_fold(value):
    return unicodedata.normalize("NFKC", str(value or "")).casefold()
def _tokens(text):
    return [t for t in _NONALNUM.sub(" ", _word_fold(text)).split() if t]
def _norm_stance(v):
    if v is None:
        return ""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return "against" if v < 0 else "supports"
    s = str(v).strip().casefold()
    return "against" if s in _CONTRA else s
def _decode_challenge_claims(raw, max_claims, max_chars):
    if isinstance(raw, dict):
        raw = [raw]
    data, err = _as_list(raw)
    if err:
        return [], False, err
    truncated = len(data) > max_claims
    out = []
    for item in data[:max_claims]:
        if not isinstance(item, dict):
            return [], False, "each claim must be an object"
        text = _cap(item.get("text") or item.get("id") or "", max_chars)
        if not text:
            return [], False, "each claim needs a non-empty text or id"
        conf = item.get("confidence")
        try:
            conf = float(conf) if conf not in (None, "") else None
        except (TypeError, ValueError):
            conf = None
        ev = item.get("evidence") or []
        stances = [_norm_stance(e.get("stance") if isinstance(e, dict) else e)
                   for e in ev] if isinstance(ev, list) else []
        out.append({"id": _cap(item.get("id") or text, 80), "text": text, "confidence": conf,
                    "stances": stances, "scope": _cap(item.get("scope") or "", max_chars)})
    return out, truncated, ""
def _gen_queries(claim, strategies, goal_tokens, as_of, seen, max_chars):
    base = _cap(claim["text"], max_chars)
    rows, skipped = [], 0
    for strat in strategies:
        q, reason = "", ""
        if strat == "negate_quantifier":
            m = _QUANT_RE.search(base)
            if m:
                q = base[:m.start()] + _QUANT[m.group(1).lower()] + base[m.end():]
                reason = "negated universal quantifier"
        elif strat == "reverse_relation":
            m = _REL_RE.search(base)
            if m:
                q = base[:m.start()] + _REL.get(m.group(1).lower(), m.group(1).lower()) + base[m.end():]
                reason = "reversed relation direction"
        elif strat in _CUE:
            q = base + " " + _CUE[strat]
            reason = "appended " + strat.replace("_", " ") + " cue"
            if goal_tokens and strat in ("limitation_search", "counterexample_search"):
                q += " " + goal_tokens[0]
                reason = "added goal cue"
        elif strat == "scope_challenge":
            m = _YEAR.search((as_of or "") + " " + (claim.get("scope") or ""))
            if m:
                q = base + " before " + m.group(1)
                reason = "challenged time scope"
            elif claim.get("scope"):
                q = base + " outside " + claim["scope"]
                reason = "challenged population scope"
        if not q:
            continue
        q, key = _cap(q, max_chars), _qkey(q)
        if len(key) < 6 or key in seen:
            skipped += 1
            continue
        seen.add(key)
        rows.append({"source_claim": claim["id"], "query": q, "strategy": strat,
                     "reason": _cap(reason, max_chars)})
    return rows, skipped
def _run_challenge(p, state, caps, config):
    o = _opts(p, config)
    raw = p.get("claims_json")
    if raw in (None, ""):
        raw = p.get("claims") or p.get("claim")
    if isinstance(raw, str) and raw.strip().startswith("{"):
        raw = [raw]
    claims, ctr, err = _decode_challenge_claims(raw, caps["max_claims"], caps["max_chars"])
    if err:
        return None, err, False
    if not claims:
        return None, "claims must contain at least one claim", False
    sraw = o.get("strategies")
    if sraw in (None, "", []):
        strategies, sok = list(_STRATEGIES), True
    else:
        chosen = [str(x).strip() for x in (sraw if isinstance(sraw, list) else [sraw])]
        sok = all(s in _STRATEGIES for s in chosen)
        strategies = [s for s in _STRATEGIES if s in chosen] if sok else []
    if not sok:
        return None, "bad strategies", False
    min_conf = _int(o.get("min_confidence", o.get("min_conf", caps["min_conf"])), caps["min_conf"], 0, 100)
    goal, gtr = _cap_ex(o.get("goal") or p.get("goal") or "", caps["max_chars"])
    as_of, atr = _cap_ex(o.get("as_of") or p.get("as_of") or "", caps["max_chars"])
    tried = o.get("tried") or p.get("tried") or []
    tried = tried if isinstance(tried, list) else []
    goal_tokens = [t for t in _tokens(goal) if len(t) > 2][:3]
    seen = set(k for q in tried if (k := _qkey(q)))
    rows, challenges, unassailable, skipped, bias = [], [], [], 0, []
    for claim in claims:
        if claim["confidence"] is not None and claim["confidence"] >= min_conf and "against" not in claim["stances"]:
            bias.append(claim["id"])
        crows, cskip = _gen_queries(claim, strategies, goal_tokens, as_of, seen, caps["max_chars"])
        skipped += cskip
        if crows:
            rows.extend(crows)
            if claim["id"] not in challenges:
                challenges.append(claim["id"])
        else:
            unassailable.append({"claim": claim["id"], "reason": "no safe disconfirmation angle found"})
    tr = len(rows) > caps["max_rows"]
    rows = rows[:caps["max_rows"]]
    counts = {s: sum(1 for r in rows if r["strategy"] == s) for s in strategies}
    search, t1 = _handoff({"app": "web_search", "params": {"query": rows[0]["query"]}}) if rows else ("", False)
    planner, t2 = (_handoff({"app": "research_loop", "mode": "plan",
                             "params": {"goal": rows[0]["query"], "query": rows[0]["query"]}, "more": rows[1:]})
                   if rows else ("", False))
    res = {"success": True, "mode": "challenge", "input_count": len(claims), "rows": rows, "counts": counts,
           "challenges": challenges[:30], "unassailable": unassailable[:30], "bias_flag": bool(bias),
           "challenge_queries": [r["query"] for r in rows], "search_params": search, "planner_params": planner,
           "verdict": f"bias={'yes' if bias else 'no'}",
           "next_action": "reopen research_loop fetch/plan to challenge biased claims" if bias else "",
           "truncated": bool(tr or ctr or gtr or atr or t1 or t2)}
    return res, "", res["truncated"]

# ------------------------------ reconcile mode ------------------------------
_FOLD = re.compile(r"[^a-z0-9]+")
_YEAR4 = re.compile(r"^(19|20)\d{2}$")
def _fold_metric(raw):
    return _FOLD.sub(" ", str(raw or "").lower()).strip()
def _parse_value(raw, unit):
    unit = _cap(unit, 80) if unit not in (None, "") else ""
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
            suffix, s = "%", s[:-1].strip()
        mult = 1000.0 if s and s[-1] in "kK" else 1.0
        if mult > 1:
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
    if raw in (None, ""):
        return None
    s = str(raw).strip()
    try:
        return date.fromisoformat(s[:10])
    except (ValueError, TypeError):
        pass
    if _YEAR4.match(s):
        try:
            return date(int(s), 1, 1)
        except ValueError:
            return None
    return None
def _fmt_num(v):
    return str(int(round(v))) if abs(v - round(v)) < _EPS else f"{v:.4g}"
def _fmt_val(e):
    return f"{_fmt_num(e['value'])} {e['unit']}".strip()
def _run_reconcile(p, state, caps, config):
    o = _opts(p, config)
    data, err = _as_list(p.get("observations_json"))
    if err:
        return None, "observations_json must be a valid JSON array", False
    if not data:
        return None, "observations_json must contain at least one observation", False
    tol = _float(p.get("tolerance", o.get("tolerance", 0.02)), 0.02, 0.0, 1.0)
    aliases, _ae = _as_obj(o.get("aliases") or p.get("aliases_json") or "{}")
    truncated = len(data) > caps["max_obs"]
    obs = []
    for idx, item in enumerate(data[:caps["max_obs"]]):
        if not isinstance(item, dict) or item.get("metric") in (None, ""):
            return None, f"observation #{idx + 1} needs a metric", False
        val, unit, verr = _parse_value(item.get("value"), item.get("unit"))
        if verr:
            return None, f"observation #{idx + 1}: {verr}", False
        folded = _fold_metric(item["metric"])
        if not folded:
            return None, f"observation #{idx + 1} has empty metric name", False
        d = _parse_date(item.get("date"))
        url = _cap(item.get("url"), caps["max_chars"])
        source = _cap(item.get("source"), caps["max_chars"])
        if not source and url:
            try:
                source = _cap(urlparse(url).hostname or url, 80)
            except Exception:
                source = _cap(url, 80)
        obs.append({"idx": idx, "key": aliases.get(folded, folded), "display": _cap(item["metric"], 80),
                    "value": val, "unit": unit, "date": d, "date_str": d.isoformat() if d else "",
                    "source": source or "unknown", "method": _cap(item.get("method"), 80)})
    groups = {}
    for ob in obs:
        groups.setdefault(ob["key"], []).append(ob)
    truncated = truncated or len(groups) > caps["max_metrics"]
    metrics, conflicts, resolved_n, conflict_n = [], [], 0, 0
    for key, group in list(groups.items())[:caps["max_metrics"]]:
        ordered = sorted(group, key=lambda ob: (
            1 if ob["date"] else 0, ob["date"].toordinal() if ob["date"] else 0, ob["idx"]), reverse=True)
        cur, others = ordered[0], ordered[1:]
        eps = max(abs(cur["value"]), _EPS)
        agree, dissent = [], []
        for ob in others:
            ratio = abs(ob["value"] - cur["value"]) / eps
            verdict, _d, _e = _compare(ratio, tol, 0.0, "lte")  # shared comparator
            (agree if verdict == "confirmed" else dissent).append(ob)
        values = [ob["value"] for ob in group]
        spread = min((max(values) - min(values)) / eps, 1e6)
        resolved = (not dissent or (cur["date"] is not None and all(
            ob["date"] is not None and ob["date"] < cur["date"] for ob in dissent)))
        metrics.append({"metric": cur["display"], "current": _fmt_val(cur), "unit": cur["unit"],
                        "current_date": cur["date_str"], "current_source": cur["source"],
                        "agree": [_fmt_val(ob) for ob in agree[:caps["max_rows"]]],
                        "dissent": [_fmt_val(ob) for ob in dissent[:caps["max_rows"]]],
                        "spread": round(spread, 4), "resolved": resolved})
        if resolved:
            resolved_n += 1
            continue
        conflict_n += 1
        method_mismatch = any(ob["method"] and cur["method"] and ob["method"] != cur["method"] for ob in dissent)
        conflicts.append({"metric": cur["display"], "current": _fmt_val(cur),
                          "current_source": cur["source"],
                          "dissent": [_fmt_val(ob) for ob in dissent[:caps["max_rows"]]],
                          "reason": "method_mismatch" if method_mismatch else "recent_dissent",
                          "verdict": "refuted"})
        if len(conflicts) > caps["max_rows"]:
            conflicts, truncated = conflicts[:caps["max_rows"]], True
    clean = conflict_n == 0
    vp = {}
    if conflicts:
        top = conflicts[0]
        vp = {"op": "set", "name": top["metric"], "claim": f"{top['metric']} is {top['current']}",
              "evidence": [{"text": f"{top['metric']} = {top['current']}",
                            "source": top["current_source"], "stance": "supports"}]}
    res = {"success": True, "mode": "reconcile", "observation_count": len(obs), "metric_count": len(metrics),
           "resolved_count": resolved_n, "conflict_count": conflict_n, "clean": clean,
           "metrics": metrics, "conflicts": conflicts, "rows": metrics, "verdict_params": vp,
           "verdict": f"conflicts={conflict_n} clean={'yes' if clean else 'no'}",
           "next_action": "" if clean else "verify top conflict with recompute / claim_verdict",
           "truncated": bool(truncated)}
    return res, "", res["truncated"]

# ------------------------------ recompute mode ------------------------------
_METRICS = {"count", "sum", "mean", "median", "min", "max", "unique_count", "rate"}
_CHECKS = {"eq", "gte", "lte"}
_FILTER_OPS = {"eq", "ne", "gt", "gte", "lt", "lte", "contains"}
def _coerce_float(v):
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        f = float(v)
    elif isinstance(v, str):
        try:
            f = float(v.strip())
        except (TypeError, ValueError):
            return None
    else:
        return None
    return None if (f != f or math.isinf(f)) else f
def _cell(row, col):
    try:
        return row.get(col)
    except AttributeError:
        return None
def _apply_filter(rows, col, op, want):
    if not col:
        return None
    out = []
    for row in rows:
        cell = _cell(row, col)
        if op == "contains":
            if str(want).casefold() in str(cell if cell is not None else "").casefold():
                out.append(row)
            continue
        a, b = _coerce_float(cell), _coerce_float(want)
        if a is not None and b is not None:
            hit = {"eq": a == b, "ne": a != b, "gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]
        else:
            sa, sb = str(cell if cell is not None else "").casefold(), str(want if want is not None else "").casefold()
            hit = sa == sb if op == "eq" else (sa != sb if op == "ne" else False)
        if hit:
            out.append(row)
    return out
def _compute(metric, rows, col):
    if metric not in _METRICS:
        return None, f"bad metric: {metric}"
    if metric == "count":
        return float(len(rows)), ""
    if not col:
        return None, "missing column"
    if not any(col in row for row in rows):
        return None, f"missing column: {col}"
    if metric == "unique_count":
        seen = set()
        for row in rows:
            cell = _cell(row, col)
            f = _coerce_float(cell)
            seen.add(f if f is not None else str(cell).casefold())
        return float(len(seen)), ""
    if metric == "rate":
        hits = 0
        for row in rows:
            cell = _cell(row, col)
            f = _coerce_float(cell)
            if (f is not None and f != 0) or (f is None and bool(cell)):
                hits += 1
        return (hits / len(rows), "") if rows else (None, "empty denominator")
    values = []
    for row in rows:
        f = _coerce_float(_cell(row, col))
        if f is None:
            return None, f"non-numeric value in column: {col}"
        values.append(f)
    if not values:
        return None, f"no values in column: {col}"
    fn = {"sum": sum, "mean": statistics.fmean, "median": statistics.median, "min": min, "max": max}[metric]
    return float(fn(values)), ""
def _run_recompute(p, state, caps, config):
    o = _opts(p, config)
    rows, err = _as_list(p.get("rows_json"))
    if err:
        return None, f"rows_json {err}", False
    claims, err = _as_list(p.get("claims_json") or p.get("claims"))
    if err:
        return None, f"claims_json {err}", False
    if not rows:
        return None, "rows must not be empty", False
    if not claims:
        return None, "claims must not be empty", False
    tol = _float(p.get("tolerance", o.get("tolerance", 0.0)), 0.0, 0.0, 1e9)
    cmp_default = str(p.get("cmp") or o.get("cmp") or "eq").strip().lower()
    truncated = len(rows) > caps["max_rows"] or len(claims) > caps["max_claims"]
    rows, claims = rows[:caps["max_rows"]], claims[:caps["max_claims"]]
    clean_rows = []
    for item in rows:
        if not isinstance(item, dict):
            return None, "each row must be an object", False
        clean_rows.append(item)
    out, confirmed, refuted, indeterminate = [], 0, 0, 0
    disc, indet, computed_map, verdicts = [], [], {}, {}
    for idx, raw in enumerate(claims):
        if not isinstance(raw, dict):
            return None, "each claim must be an object", False
        cid = _cap(raw.get("id") or f"c{idx + 1}", 80) or f"c{idx + 1}"
        text = _cap(raw.get("text") or "", caps["max_chars"])
        metric = str(raw.get("metric") or "").strip().lower()
        col = _cap(raw.get("column") or "", caps["max_chars"])
        check = str(raw.get("check") or cmp_default).strip().lower()
        value = _coerce_float(raw.get("value"))
        ctol = _float(raw.get("tolerance", tol), tol, 0.0, 1e9)
        rtol = _float(raw.get("relative_tol", o.get("relative_tol", 0.0)), 0.0, 0.0, 1e9)
        if value is None or check not in _CHECKS:
            indeterminate += 1
            indet.append(cid)
            reason = "invalid claimed value" if value is None else f"bad check: {check}"
            out.append({"id": cid, "metric": metric, "computed": None, "claimed": raw.get("value"),
                        "delta": None, "check": check, "verdict": "indeterminate", "reason": reason})
            verdicts[cid] = {"name": cid, "claim": text, "evidence": [{"text": reason, "source": _APP_ID, "stance": "neutral"}]}
            continue
        scoped = clean_rows
        filter_err = ""
        if "filter" in raw and isinstance(raw["filter"], dict) and raw["filter"]:
            flt = raw["filter"]
            fop = str(flt.get("op") or "eq").strip().lower()
            if fop not in _FILTER_OPS:
                filter_err = f"bad filter op: {fop}"
            else:
                scoped = _apply_filter(clean_rows, _cap(flt.get("column") or "", caps["max_chars"]),
                                       fop, flt.get("value"))
                if scoped is None:
                    filter_err = "bad filter column"
        if filter_err:
            computed, reason = None, filter_err
        else:
            computed, reason = _compute(metric, scoped, col)
        if computed is None:
            verdict, delta = "indeterminate", None
        else:
            eff = max(ctol, rtol * abs(value), _EPS)
            verdict, delta, _e = _compare(computed, value, eff, check)  # shared comparator
        if verdict == "confirmed":
            confirmed += 1
        elif verdict == "refuted":
            refuted += 1
            disc.append(cid)
        else:
            indeterminate += 1
            indet.append(cid)
        if computed is not None:
            computed_map[cid] = round(computed, 6)
        out.append({"id": cid, "text": text, "metric": metric,
                    "computed": round(computed, 6) if computed is not None else None,
                    "claimed": value, "delta": delta, "check": check, "verdict": verdict,
                    "reason": _cap(reason, caps["max_chars"])})
        stance = "supports" if verdict == "confirmed" else ("contradicts" if verdict == "refuted" else "neutral")
        verdicts[cid] = {"name": cid, "claim": text, "evidence": [{
            "text": _cap(f"recomputed {metric} = {computed} (claimed {value}) — {reason}", caps["max_chars"]),
            "source": _APP_ID, "stance": stance}]}
    clean = refuted == 0 and indeterminate == 0 and bool(out)
    reconcile_json, t1 = _handoff({"observations": computed_map}) if computed_map else ("", False)
    verdict_json, t2 = _handoff(verdicts) if verdicts and not clean else ("", False)
    res = {"success": True, "mode": "recompute", "row_count": len(rows), "claim_count": len(out),
           "confirmed": confirmed, "refuted": refuted, "indeterminate": indeterminate, "clean": clean,
           "rows": out, "discrepancy_ids": disc, "indeterminate_ids": indet,
           "verdict": f"confirmed={confirmed} refuted={refuted} indeterminate={indeterminate}",
           "reconcile_json": reconcile_json, "verdict_json": verdict_json,
           "next_action": "" if clean else "recheck refuted numeric claims via reconcile / claim_verdict",
           "truncated": bool(truncated or t1 or t2)}
    return res, "", res["truncated"]

# ------------------------------ dispatch ------------------------------
def _fail(mode, op, err, state):
    new = dict(state)
    new.update({"has_executed": True, "last_mode": mode, "last_op": op, "last_error": err})
    return {"success": False, "mode": mode, "op": op, "verdict": "error", "rows": [],
            "error": err, "truncated": False,
            "past_action_summary": f"claim_audit failed: {err}", "_state": new}
def execute_claim_audit(p, config, state):
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    mode = str(p.get("mode") or "drift").strip().lower()
    op = str(p.get("op") or "run").strip().lower()
    caps = {
        "max_chars": _int(p.get("max_chars", config.get("max_chars", 240)), 240, 1, 1000),
        "max_rows": _int(p.get("max_rows", config.get("max_rows", 30)), 30, 1, 100),
        "max_claims": _int(p.get("max_claims", config.get("max_claims", 30)), 30, 1, 60),
        "max_snaps": _int(p.get("max_snapshots", config.get("max_snapshots", 12)), 12, 1, 30),
        "max_obs": _int(p.get("max_observations", config.get("max_observations", 80)), 80, 1, 200),
        "max_metrics": _int(p.get("max_metrics", config.get("max_metrics", 24)), 24, 1, 50),
        "threshold": _int(p.get("confidence_delta", config.get("confidence_delta", 15)), 15, 1, 50),
        "min_conf": _int(p.get("min_confidence", config.get("min_confidence", 60)), 60, 0, 100),
    }
    if op not in ("run", "list", "clear"):
        return _fail(mode, op, f"Unknown op: {op}", state)
    if op == "clear":
        out = {"success": True, "mode": mode, "op": "clear", "verdict": "cleared", "rows": [],
               "truncated": False, "past_action_summary": "claim_audit: cleared", "_state": _empty_state()}
        return out
    if mode not in _MODES:
        return _fail(mode, op, f"Unknown mode: {mode} (want {', '.join(_MODES)})", state)
    if op == "list":
        prior = state.get("prior") or []
        rows = ([{"claim": v.get("claim", ""), "stance": v.get("stance", "")}
                 for v in prior[:caps["max_rows"]]] if mode == "drift" else [])
        out = {"success": True, "mode": mode, "op": "list", "verdict": f"prior={len(rows)}", "rows": rows,
               "truncated": False, "past_action_summary": "claim_audit: listed", "_state": state}
        return out
    try:
        if mode == "drift":
            res, err, tr = _run_drift(p, state, caps)
        elif mode == "challenge":
            res, err, tr = _run_challenge(p, state, caps, config)
        elif mode == "reconcile":
            res, err, tr = _run_reconcile(p, state, caps, config)
        else:
            res, err, tr = _run_recompute(p, state, caps, config)
    except Exception as e:  # noqa: BLE001 - clean failure, never crash the tab
        res, err, tr = None, str(e), False
    if err or res is None:
        return _fail(mode, op, err or "unknown error", state)
    res["op"] = op
    res["past_action_summary"] = f"claim_audit {mode}: {res.get('verdict', '')}"
    new = dict(state)
    new.update({"has_executed": True, "last_mode": mode, "last_op": op, "last_error": "",
                "truncated": bool(res.get("truncated")), "last": res})
    if mode == "drift":
        snaps = _decode_snapshots(p, state, caps["max_snaps"], caps["max_chars"], caps["max_rows"])[0]
        if snaps:
            new["prior"] = snaps[-1]["verdicts"][:caps["max_rows"]]
    res["_state"] = new
    res["audit_state"] = _cap(json.dumps({k: new.get(k) for k in (
        "last_mode", "last_error", "truncated")}, ensure_ascii=False), 600)
    return res
def generate_claim_audit_interface(p, tab_label=None):
    state = _load_state(p.get(_STATE_KEY))
    if not state and isinstance(p.get("state_json"), str):
        state = _as_obj(p.get("state_json"))[0]
    last = state.get("last") if isinstance(state.get("last"), dict) else {}
    err = state.get("last_error") or ""
    mode = state.get("last_mode") or "drift"
    result = {"success": not err, "error": err} if state.get("has_executed") else None
    request = [f"  Mode: {mode}  Verdict: {_cap(last.get('verdict', ''), 110)}"]
    if state.get("truncated"):
        request.append("  ... (truncated)")
    request.append("")

    def success_lines(_res):
        lines = []
        if mode == "drift":
            for r in (last.get("claims") or [])[:8]:
                lines.append(f"  {_cap(str(r.get('key', '')), 40)} — {r.get('status', '')} "
                             f"({_cap(str(r.get('reason', '')), 90)})")
            lines.append(f"  Trustworthy: {'yes' if last.get('trustworthy') else 'no'}  Counts: {last.get('counts', {})}")
        elif mode == "challenge":
            lines.append(f"  Bias risk: {'yes' if last.get('bias_flag') else 'no'}  Rows: {len(last.get('rows') or [])}")
            for r in (last.get("rows") or [])[:8]:
                lines.append(f"  [{r.get('strategy', '')}] {_cap(str(r.get('query', '')), 120)}")
        elif mode == "reconcile":
            lines.append(f"  Metrics: {last.get('metric_count', 0)}  Conflicts: {last.get('conflict_count', 0)}  "
                         f"Clean: {'yes' if last.get('clean') else 'no'}")
            for m in (last.get("metrics") or [])[:6]:
                lines.append(f"  - {m.get('metric', '')}: {m.get('current', '')} "
                             f"agree={len(m.get('agree', []))} dissent={len(m.get('dissent', []))}")
            for c in (last.get("conflicts") or [])[:4]:
                lines.append(f"  ! {c.get('metric', '')}: {c.get('current', '')} vs {', '.join(c.get('dissent', []))}")
        else:
            lines.append(f"  Rows: {last.get('row_count', 0)}  Claims: {last.get('claim_count', 0)}  "
                         f"OK: {last.get('confirmed', 0)}  Refuted: {last.get('refuted', 0)}")
            for r in (last.get("rows") or [])[:8]:
                lines.append(f"  {r.get('id', '')} {r.get('metric', '')} = {r.get('computed')} "
                             f"(claimed {r.get('claimed')}) {r.get('verdict', '')}")
        nxt = _cap(str(last.get("next_action") or ""), 150)
        if nxt:
            lines.append("  Next: " + nxt)
        return lines

    rendered = build_interface(_APP_ID, tab_label, request, result, success_lines, _EMPTY_HINT)
    return truncate_lines(rendered, max_lines=_INTERFACE_LINES)[0]

class ClaimAuditHandler(AppHandler):
    def generate_interface(self, params, tab_label=None):
        return generate_claim_audit_interface(params, tab_label=tab_label)

    def execute(self, params):
        agent_id = params.get("agent_id")
        tab_label = params.get("_tab_label") or params.get("tab_label")
        state = _load_state(params.get(_STATE_KEY))
        if not state:
            state = _tab_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
        if not state:
            state = _STATE.get(str(agent_id or ""), {})
        result = execute_claim_audit(params, config=_app_config_from(params, self), state=state)
        new_state = result.get("_state", {})
        _STATE[str(agent_id or "")] = dict(new_state)
        if tab_label:
            result["_update_tabs"] = [{"app_id": _APP_ID, "tab_label": tab_label,
                                       "params": {_STATE_KEY: new_state, "agent_id": agent_id}}]
        return result

    def get_action_summary(self, params, result):
        return result.get("past_action_summary") or f"claim_audit: {result.get('mode', 'drift')}"
