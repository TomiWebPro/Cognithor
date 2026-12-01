from __future__ import annotations
"""Mid/post-run diagnostic pipeline: eight lenses, one shared comparison engine.

Extension-only: stdlib + AppHandler + apps._lib.* only. One offline, read-only
tab-state app: no execution, no I/O, no writes outside its own tab. The mode
param selects check/drift/diagnose/replan/report/bridge/shape/lineage; every
lens is a stateless diagnostic view over explicit JSON, with state_json seeding
the shape/lineage registries. Canonical state is read back from the labeled
tab's persisted params (issue #202); module _STATE is the tab-less fallback.
"""
import difflib, json, re, signal, threading, time
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.run_diagnose._shared import _cap, _clamp, _clean, _fail, _jline, _oversized, _seed_state, _tab_state, _MODES, _RegexTimeout
from apps.run_diagnose._shared import _APP_ID, _STATE, _STATE_KEY, _TIMEOUT_ERROR
from apps.run_diagnose.modes_check import _mode_check  # re-exported
from apps.run_diagnose.modes_drift import _align, _mode_drift  # re-exported
from apps.run_diagnose.modes_diagnose import _mode_diagnose  # re-exported
from apps.run_diagnose.modes_replan import _mode_replan  # re-exported
from apps.run_diagnose.modes_report import _mode_report  # re-exported
from apps.run_diagnose.modes_bridge import _coerce, _dotted, _mode_bridge  # re-exported
from apps.run_diagnose.modes_shape import _mode_shape, _shape_of  # re-exported
from apps.run_diagnose.modes_lineage import _mode_lineage  # re-exported

_ENGINES = {'check': _mode_check, 'drift': _mode_drift, 'diagnose': _mode_diagnose, 'replan': _mode_replan,
            'report': _mode_report, 'bridge': _mode_bridge, 'shape': _mode_shape, 'lineage': _mode_lineage}

def execute_run_diagnose(p: dict, handler=None) -> dict:
    p = p if isinstance(p, dict) else {}
    mode = _clean(p.get('mode'), 16).lower()
    if mode not in _MODES:
        return _fail('?', 'run', 'unknown mode')
    op = _clean(p.get('op') or 'run', 24).lower() or 'run'
    _cap.deadline = time.monotonic() + 5
    rc = _clamp(p.get('max_rows'), 20, 1, 60)
    cc = _clamp(p.get('max_chars'), 300, 1, 1000)
    # Per-agent config supplies defaults; an explicit call value still wins.
    cfg = p.get('_app_config') if isinstance(p.get('_app_config'), dict) else {}
    if p.get('max_rows') is None:
        rc = _clamp(cfg.get('max_rows'), 20, 1, 60)
    if p.get('max_chars') is None:
        cc = _clamp(cfg.get('max_chars'), 300, 1, 1000)
    agent_id = _clean(p.get('agent_id'), 64)
    tab_label = p.get('_tab_label') or p.get('tab_label')
    raw = p.get('state_json')
    state = _seed_state(raw)
    if not (isinstance(raw, str) and raw.strip()):
        tabbed = _tab_state(getattr(handler, 'ctx', None), agent_id, tab_label)
        if tabbed is not None:
            state.update(tabbed)  # tab is authoritative; two labeled tabs stay independent
        else:
            state.update(_STATE.get(agent_id, {}))  # offline/tab-less fallback
    try:
        result = _ENGINES[mode](op, p, state, rc, cc)
    except _RegexTimeout:
        result = _fail(mode, op, _TIMEOUT_ERROR)
    except (ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
        result = _fail(mode, op, f'{type(exc).__name__}: {exc}')
    _STATE[agent_id] = state
    result['_state'] = state
    result['state_json'] = _jline(_cap(state, 400, result), 4000)
    result['truncated'] = bool(result.get('truncated')) or _oversized(p, rc)
    return result


def generate_run_diagnose_interface(params: dict, tab_label: Optional[str] = None) -> str:
    p = params if isinstance(params, dict) else {}
    result = p.get('result') or p.get('last_result')
    res = result if isinstance(result, dict) else {}
    mode = _clean(res.get('mode') or p.get('mode'), 16) or 'check'
    op = _clean(p.get('op') or res.get('op'), 24)
    request = [f'  Mode: {mode}']
    if op:
        request.append(f'  Op: {op}')
    def success_lines(r: dict):
        # Issue #544: seeded verdict/counts are model-controlled — cap display.
        lines = [f"  Verdict: {_jline(r.get('verdict', '-'), 200)}  " + '  '.join(
            f'{k}={_jline(v, 200)}' for k, v in (r.get('counts') or {}).items() if not isinstance(v, (dict, list)))]
        for row in (r.get('rows') or [])[:6]:
            lines.append('  - ' + _jline(row, 160))
        for key in ('adherence', 'first_divergence', 'redo_queue', 'remaining_steps', 'report',
                    'resolved_params', 'breaking', 'score', 'passed', 'valid', 'trustworthy'):
            v = r.get(key)
            if v not in (None, '', False, 0, 0.0):
                lines.append(f"  {key}: {_jline(v, 220)}")
        if r.get('shapes_json'):
            lines.append('  shapes_json: ' + _jline(r['shapes_json'], 200))
        if r.get('truncated'):
            lines.append('  (capped)')
        return lines
    hint = 'Not executed yet. Run execute with {"mode":"check","expect_json":{"required":{"ok":"boolean"}},"opts_json":{"result":{"ok":true}}}.'
    text = build_interface(_APP_ID, tab_label, request, res if res else None, success_lines, hint)
    out, _, _, _ = truncate_lines(text, max_lines=49, max_chars=10000)
    return out


class RunDiagnoseHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_run_diagnose_interface(params, tab_label=tab_label)
    def execute(self, params: dict) -> dict:
        p = params if isinstance(params, dict) else {}
        agent_id = _clean(p.get('agent_id'), 64)
        tab_label = p.get('_tab_label') or p.get('tab_label')
        result = execute_run_diagnose(p, self)
        if tab_label and result.get('success'):
            stored = {k: v for k, v in result.items() if not k.startswith('_') and k != 'state_json'}
            result['_update_tabs'] = [{'app_id': _APP_ID, 'tab_label': tab_label,
                                       'params': {'result': stored, 'state_json': result.get('state_json', ''),
                                                  _STATE_KEY: result.get('_state') or {}, 'agent_id': agent_id}}]
        return result
    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get('past_action_summary') or f"run_diagnose: {result.get('mode', '?')}/{result.get('verdict', '?')}"
