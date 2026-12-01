from __future__ import annotations
"""run_diagnose modes_replan (split from handler.py, issue #349)."""
import json
import re
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.run_diagnose._shared import *  # noqa: F401,F403

def _mode_replan(op, p, state, rc, cc):
    goal = _as_goal(p.get('goal_json'))
    plan, trace = _steps(p.get('plan_json')), _steps(p.get('trace_json'))
    opts = _parse_obj(p.get('opts_json'))
    if goal is None or plan is None or trace is None or opts is None:
        return _fail('replan', op, 'malformed goal/plan/trace/opts JSON')
    if not plan:
        return _fail('replan', op, 'empty plan')
    status = opts.get('criteria_status') if isinstance(opts.get('criteria_status'), dict) else {}
    catalog = opts.get('catalog') if isinstance(opts.get('catalog'), list) else []
    effects = opts.get('effects') if isinstance(opts.get('effects'), dict) else {}
    preserve = opts.get('preserve_completed', True) is not False
    replace = opts.get('allow_replace', True) is not False
    trace_by = {}
    for s in trace:
        trace_by[_row_step(s)] = s
    remaining, replacements, rows = [], [], []
    for step in plan[:rc]:
        label = _row_step(step)
        t = trace_by.get(label, {})
        st = t.get('status') if isinstance(t, dict) else ''
        if st in ('ok', 'passed', 'success', 'done'):
            action, reason = ('drop' if preserve else 'keep'), 'completed_ok'
        elif st in ('fail', 'failed', 'error'):
            cand = next((c for c in catalog if isinstance(c, dict) and _clean(c.get('app_id'), 64) and
                         _clean(c.get('app_id'), 64) != _clean(step.get('app_id') if isinstance(step, dict) else '', 64)), None) if replace else None
            if cand:
                action, reason = 'replace', 'catalog coverage'
                replacements.append({'failed_step': label, 'new_app_id': cand.get('app_id'), 'reason': 'catalog coverage'})
                ns = dict(step) if isinstance(step, dict) else {'label': label}
                ns['app_id'] = cand.get('app_id')
                remaining.append(ns)
            else:
                action, reason = 'keep', 'failed_no_replacement'
                remaining.append(step)
        else:
            action, reason = 'keep', 'pending'
            remaining.append(step)
        if effects.get(label) == 'irreversible' and action == 'drop':
            action = 'drop'  # never re-add an irreversible completed step
        rows.append({'label': label, 'app_id': (step.get('app_id') if isinstance(step, dict) else '') or '',
                     'status': st or 'pending', 'action': action, 'reason': reason})
    covered = set()
    for step in remaining:
        if isinstance(step, dict):
            for k in ('produces', 'consumes', 'label'):
                v = step.get(k)
                if isinstance(v, list):
                    covered |= {_clean(x, 80).lower() for x in v}
                elif isinstance(v, str) and v:
                    covered.add(v.lower())
    criteria = goal.get('criteria') if isinstance(goal.get('criteria'), list) else []
    gaps = [_criterion_id(c, i) for i, c in enumerate(criteria)
            if status.get(_criterion_id(c, i), 'unknown') in ('unsatisfied', 'unknown')
            and _criterion_id(c, i).lower() not in covered]
    ready = bool(remaining) and not gaps
    r = _base('replan', op)
    r.update({'ready': ready, 'verdict': 'ready' if ready else 'gaps',
              'remaining_steps': _jline(remaining[:rc], 2000), 'replacements': [_cap(x, cc, r) for x in replacements[:rc]],
              'gaps': gaps[:rc], 'rows': [_cap(x, cc, r) for x in rows[:rc]],
              'counts': {'planned': len(plan), 'kept': len(remaining), 'replaced': len(replacements),
                         'dropped': sum(1 for x in rows if x['action'] == 'drop'), 'gaps': len(gaps)}})
    return r


