from __future__ import annotations
"""run_diagnose modes_report (split from handler.py, issue #349)."""
import json
import re
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.run_diagnose._shared import *  # noqa: F401,F403

def _mode_report(op, p, state, rc, cc):
    goal = _as_goal(p.get('goal_json'))
    trace = _as_trace(p.get('trace_json'))
    opts = _parse_obj(p.get('opts_json'))
    if goal is None or trace is None or opts is None:
        return _fail('report', op, 'malformed goal/trace/opts JSON')
    if not goal and not trace:
        return _fail('report', op, 'missing goal and run trace')
    criteria = goal.get('criteria') if isinstance(goal.get('criteria'), list) else []
    steps = _steps(trace.get('steps') if isinstance(trace, dict) else trace) or []
    flags = opts.get('flags') if isinstance(opts.get('flags'), (dict, list)) else {}
    costs = opts.get('costs') if isinstance(opts.get('costs'), dict) else {}
    values = opts.get('values') if isinstance(opts.get('values'), dict) else {}
    flag_rows = flags.get('flags') if isinstance(flags, dict) and isinstance(flags.get('flags'), list) else (flags if isinstance(flags, list) else [])
    red = [f for f in flag_rows if isinstance(f, dict) and str(f.get('status', '')).lower() in ('fail', 'failed', 'red', 'denied', 'false')]
    step_counts = {'ok': 0, 'failed': 0, 'pending': 0, 'total': len(steps)}
    for s in steps:
        st = (s.get('status') if isinstance(s, dict) else '') or 'pending'
        step_counts['ok' if st in ('ok', 'passed', 'success', 'done') else 'failed' if st in ('fail', 'failed', 'error') else 'pending'] += 1
    met = sum(1 for c in criteria if isinstance(c, dict) and (c.get('met') is True or c.get('condition') in ('satisfied', 'true')))
    cc_counts = {'met': met, 'unmet': len(criteria) - met, 'unknown': 0, 'total': len(criteria)}
    gaps = [{'kind': 'criterion', 'name': _criterion_id(c, i), 'reason': 'unmet'}
            for i, c in enumerate(criteria) if isinstance(c, dict) and c.get('met') is not True and c.get('condition') not in ('satisfied', 'true')]
    gaps += [{'kind': 'step', 'name': _row_step(s), 'reason': 'failed'} for s in steps if isinstance(s, dict) and s.get('status') in ('fail', 'failed', 'error')]
    gaps += [{'kind': 'flag', 'name': _clean(f.get('name'), 80), 'reason': _clean(f.get('status'), 80)} for f in red]
    done = bool(criteria) and met == len(criteria) and not red
    trustworthy = done and not opts.get('drifted', False)
    outcome = opts.get('outcome') or ('delivered' if done else 'partial' if met else 'failed' if step_counts['failed'] else 'unknown')
    score = goal.get('score') if isinstance(goal.get('score'), (int, float)) else round(step_counts['ok'] / max(1, step_counts['total']), 4)
    lines = [f"Goal: {_clean(goal.get('text'), cc) if isinstance(goal, dict) else ''}"[:cc],
             f"Outcome: {outcome}  done={done}  trustworthy={trustworthy}  score={score}",
             f"Steps: ok={step_counts['ok']} failed={step_counts['failed']} pending={step_counts['pending']}",
             f"Criteria: met={met}/{len(criteria)}  Gaps: {len(gaps)}",
             f"Cost: {_clean(_jline({k: costs.get(k) for k in ('fetches', 'retries', 'wait_seconds', 'tabs') if k in costs}, cc), cc)}",
             f"Deliverables: {_clean(_jline(values, cc), cc)}"]
    for g in gaps[:rc]:
        lines.append(f"  - [{g['kind']}] {g['name']}: {g['reason']}")
    report, _, _, _ = truncate_lines('\n'.join(lines), max_lines=max(5, min(60, rc)), max_chars=8000)
    r = _base('report', op)
    r.update({'done': done, 'trustworthy': trustworthy, 'outcome': outcome, 'verdict': outcome,
              'score': score, 'report': report, 'counts': {'steps': step_counts, 'criteria': cc_counts, 'gaps': len(gaps)},
              'rows': [_cap(g, cc, r) for g in gaps[:rc]]})
    return r


