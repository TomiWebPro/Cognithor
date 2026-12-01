from __future__ import annotations
"""run_diagnose modes_diagnose (split from handler.py, issue #349)."""
import json
import re
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.run_diagnose._shared import *  # noqa: F401,F403

def _mode_diagnose(op, p, state, rc, cc):
    goal = _as_goal(p.get('goal_json'))
    trace = _as_trace(p.get('trace_json'))
    opts = _parse_obj(p.get('opts_json'))
    if goal is None or trace is None or opts is None:
        return _fail('diagnose', op, 'malformed goal_json/trace_json/opts_json')
    criteria = goal.get('criteria') if isinstance(goal.get('criteria'), list) else []
    if not criteria and isinstance(goal.get('criteria'), dict):
        criteria = list(goal['criteria'].items())
    steps = _steps(trace.get('steps') if isinstance(trace, dict) else trace) or []
    links = opts.get('links') if isinstance(opts.get('links'), dict) else {}
    checks = opts.get('checks') if isinstance(opts.get('checks'), list) else []
    if not criteria or not steps:
        return _fail('diagnose', op, 'empty goal criteria or run trace')
    redo, rows, counts = [], [], {'satisfied': 0, 'partial': 0, 'unsatisfied': 0, 'unknown': 0}
    for i, c in enumerate(criteria[:rc]):
        cid = _criterion_id(c, i)
        owners = links.get(cid) if isinstance(links.get(cid), list) else None
        if owners is None:
            token = _clean(c.get('field') or cid, 80).lower() if isinstance(c, dict) else cid.lower()
            owners = [_row_step(s) for s in steps if token and token in _jline(s, 400).lower()]
        owner_steps = [s for s in steps if _row_step(s) in owners]
        field = _clean(c.get('field'), 80) if isinstance(c, dict) else ''
        cond = c.get('condition') if isinstance(c, dict) else 'exists'
        target = c.get('value') if isinstance(c, dict) else None
        if isinstance(c, dict) and 'met' in c:
            verdict = 'satisfied' if c['met'] else 'unsatisfied'
        elif not owner_steps:
            verdict = 'unknown'
        else:
            ok_steps = [s for s in owner_steps if isinstance(s, dict) and s.get('status') in (None, 'ok', 'passed', 'success')]
            vals = []
            for s in owner_steps:
                obs = _observed(s)
                vals.append(obs.get(field, obs.get('_summary')) if field else obs.get('_summary'))
            sat = any(_cond_ok(cond, v, target) for v in vals)
            bad = any(isinstance(s, dict) and s.get('status') in ('fail', 'failed', 'error') for s in owner_steps)
            verdict = 'satisfied' if (ok_steps and sat) else ('partial' if sat else 'unsatisfied' if bad or owner_steps else 'unknown')
        counts[verdict] = counts.get(verdict, 0) + 1
        rows.append({'id': cid, 'verdict': verdict, 'matched_steps': owners[:5], 'reason': _jline(target, cc)})
        if verdict in ('unsatisfied', 'partial'):
            for s in owner_steps:
                redo.append({'step': _row_step(s), 'app_id': (s.get('app_id') if isinstance(s, dict) else '') or '',
                             'reason': f'{cid}:{verdict}', 'criterion_ids': [cid]})
    done = all(v == 'satisfied' for v in [r['verdict'] for r in rows]) and bool(rows)
    r = _base('diagnose', op)
    r.update({'done': done, 'verdict': 'done' if done else 'needs_repair', 'counts': counts,
              'rows': [_cap(x, cc, r) for x in rows[:rc]],
              'redo_queue': _jline(redo[:rc], 800), 'score': round(counts['satisfied'] / max(1, len(rows)), 4),
              'checks_seen': len(checks)})
    return r


