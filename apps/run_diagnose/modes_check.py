from __future__ import annotations
"""run_diagnose modes_check (split from handler.py, issue #349)."""
import json, re, time
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.run_diagnose._shared import *  # noqa: F401,F403

def _mode_check(op, p, state, rc, cc):
    expect = _parse_obj(p.get('expect_json'))
    opts = _parse_obj(p.get('opts_json'))
    if expect is None or opts is None:
        return _fail('check', op, 'malformed expect_json/opts_json')
    result = opts.get('result') if isinstance(opts.get('result'), dict) else {}
    context = opts.get('context') if isinstance(opts.get('context'), dict) else {}
    strict = opts.get('strict', True) is not False
    required = expect.get('required') if isinstance(expect.get('required'), dict) else {}
    forbid = expect.get('forbid') if isinstance(expect.get('forbid'), list) else []
    nonempty = expect.get('non_empty') if isinstance(expect.get('non_empty'), list) else []
    rules = expect.get('rules') if isinstance(expect.get('rules'), dict) else {}
    issues, binding = [], dict(result)
    for key, typ in list(required.items())[:rc]:
        if key not in result:
            issues.append({'key': key, 'reason': 'missing', 'expected': typ})
        elif not _type_ok(result[key], typ):
            issues.append({'key': key, 'reason': 'retyped', 'expected': typ, 'actual': _type(result[key])})
    for key in list(forbid)[:rc]:
        if key in result:
            issues.append({'key': key, 'reason': 'forbidden'})
            binding.pop(key, None)
    for key in list(nonempty)[:rc]:
        if key not in result or result[key] in ('', [], {}, None):
            issues.append({'key': key, 'reason': 'empty'})
    # One wall-clock budget for all rules in this pass. Check it before each
    # rule (not only in _cap after the fact) so a late rule cannot stall the
    # turn; _regex_search additionally interrupts a single runaway search.
    deadline = getattr(_cap, 'deadline', time.monotonic() + 5)
    try:
        for key, rule in list(rules.items())[:rc]:
            if time.monotonic() > deadline:
                raise _RegexTimeout()
            if key in result and not _rule_ok(result[key], rule, deadline):
                issues.append({'key': key, 'reason': 'rule', 'expected': _jline(rule, cc)})
    except _RegexTimeout:
        return _fail('check', op, _TIMEOUT_ERROR)
    passed = not issues
    binding.update(context)
    r = _base('check', op)
    r.update({'passed': passed, 'ready': passed if strict else True,
              'verdict': 'passed' if passed else 'failed',
              'counts': {'checked': len(required) + len(forbid) + len(nonempty) + len(rules), 'issues': len(issues)},
              'rows': [_cap(i, cc, r) for i in issues[:rc]], 'binding': _cap(binding, cc, r)})
    return r


