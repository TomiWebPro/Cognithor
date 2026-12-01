from __future__ import annotations
"""diagnose modes_causes: _score_causes, _mode_causes (split from handler.py, issue #349)."""
import ast, json, math, os, re, textwrap
from collections import Counter
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import resolve_fs_path
from core.app.app_manager import AppHandler

from apps.diagnose._shared import *  # noqa: F401,F403

def _score_causes(failures, frames, ev, symptoms, rows, top_k):
    """One deterministic cause-ranker core (folded hypothesis_ranker)."""
    evidence = []
    for f in failures[:rows]:
        if isinstance(f, dict):
            evidence.append((" ".join(str(f.get(m) or "") for m in ("message", "reason", "error", "signature", "name")), 3))
    for fr in frames[:rows]:
        evidence.append((" ".join(str(fr.get(k) or "") for k in ("text", "source_line", "source", "func", "file")), 3)
                        if isinstance(fr, dict) else (str(fr), 3))
    for key, weight in (("changes", 2), ("errorpaths", 3), ("callsites", 3)):
        for r in (ev.get(key) or [])[:rows]:
            evidence.append((" ".join(str(r.get(k) or "") for k in
                                      ("symbol", "path", "raise", "kind", "reason", "message", "file")), weight)
                            if isinstance(r, dict) else (str(r), weight))
    if symptoms:
        evidence.append((str(symptoms)[:600], 1))
    scores, signals = {}, {}
    for category, cues in _CAUSE_SIGNALS:
        matched = []
        for text, weight in evidence:
            low = " " + " ".join(str(text).lower().split()) + " "
            for cue in cues:
                if cue in low and cue not in matched:
                    matched.append(cue)
                    scores[category] = min(30, scores.get(category, 0) + weight)
            if len(matched) >= rows:
                break
        if matched:
            signals[category] = matched[:rows]
    for f in failures[:rows]:
        cat = _CAUSE_MAP.get(str(f.get("category") or f.get("kind") or "").strip()) if isinstance(f, dict) else None
        if cat in scores:
            scores[cat] = min(30, scores[cat] + 1)
    ordered = sorted(scores, key=lambda c: (-scores[c], _CAUSE_ORDER.index(c), c))[:rows]
    return [{"category": c, "score": scores[c],
             "confidence": "high" if scores[c] >= 8 else ("medium" if scores[c] >= 4 else "low"),
             "signals": signals.get(c, [])[:top_k],
             "reason": f"{c}: " + ", ".join(signals.get(c, [])[:3])} for c in ordered]
def _mode_causes(p, rows, n, top_k):
    failures, err = _as_list(p.get("failures_json"), "failures_json")
    if err or len(failures) > _INPUT_CAP:
        return _fail("causes", err or f"failures_json has {len(failures)} rows (max {_INPUT_CAP})")
    tb = p.get("traceback_json")
    if isinstance(tb, str):
        try: tb = json.loads(tb)
        except (ValueError, TypeError): pass
    frames, err = _as_list([tb] if isinstance(tb, dict) else tb, "traceback_json")
    if err: return _fail("causes", err)
    ev = _evidence(p)
    symptoms = ev.get("symptoms") or ev.get("tokens") or ""
    if not failures and not frames and not symptoms and not any(ev.get(k) for k in ("changes", "errorpaths", "callsites")):
        return _fail("causes", "no evidence supplied (failures_json/traceback_json/evidence_json)")
    ranked = _score_causes(failures, frames, ev, symptoms, rows, top_k)
    top = ranked[0]["category"] if ranked else ""
    tie = len(ranked) > 1 and ranked[0]["score"] == ranked[1]["score"]
    pair = tuple(r["category"] for r in ranked[:2])
    disc = _DISCRIM.get(pair, f"re-run the targeted probe for {pair[0]}" if pair else "")
    repro_params = ""
    if ranked:
        cat = next((f.get("category") or f.get("kind") for f in failures if isinstance(f, dict)), "other")
        tb = {"exception_type": _KIND_EXC.get(cat, "Exception"),
              "frames": [fr for fr in frames if isinstance(fr, dict)][:rows], "message": str(symptoms)[:n]}
        repro_params = _paste({"mode": "repro", "traceback_json": json.dumps(tb),
                               "source": "def reproduce():\n    pass\n"})
    return {"success": True, "mode": "causes", "verdict": f"hypotheses={len(ranked)} top={top or 'none'}",
            "counts": {"hypothesis_count": len(ranked), "failure_count": len(failures)},
            "hypotheses": ranked, "rows": ranked, "top_cause": top, "tie": tie,
            "discriminating_test": disc, "repro_params": repro_params,
            "truncated": len(ranked) > rows,
            "past_action_summary": f"diagnose causes: hypotheses={len(ranked)} top={top or 'none'} tie={tie}"}
# ------------------------------ blame ------------------------------
