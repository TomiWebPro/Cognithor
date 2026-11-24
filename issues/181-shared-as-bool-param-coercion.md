# [P2] Twelve apps reimplement the same `_as_bool` param coercion; no shared helper provides it

- Status: done
- Area: leverage
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/api_diff/handler.py:55`, `apps/change_impact/handler.py:66`, `apps/regression_proof/handler.py:77`, `apps/test_coverage_map/handler.py:61`, `apps/test_selector/handler.py:60`, `apps/toolchain_probe/handler.py:74`, `apps/sqlite_query/handler.py:60`, `apps/git/handler.py:39`, `apps/python_sandbox/handler.py:209`, `apps/search_pool/handler.py:60`, `apps/code_gate/handler.py:44`, `apps/code_scan/handler.py:86` — local `_as_bool` definitions
  - `apps/_lib/` — contains only `fs.py`, `interface.py`, `output.py`, `path_guard.py`; no boolean coercion helper
  - `proposals/_lib-requests.md:1299-1355` (issue #089 request: `exec_utils.py` with `coerce_int` + `attach_tab_update` only), and `:1893-1896` (split-list request mentioning "numeric/bool coercion" in prose, not as a requested API)
  - `issues/089-shared-app-param-coercion-and-tab-snapshot-helper-p1.md:30-35` (done; suggested "optional string/bool coercers as needed" but shipped only `coerce_int`)

## Problem

A grep for `def _as_bool` across `apps/*/handler.py` finds twelve independent
copies. Eight are near-identical; the canonical form (`apps/api_diff/handler.py:55`):

```python
def _as_bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)
```

The variants already disagree on the accepted vocabulary and default:
`apps/git/handler.py:39` and `apps/python_sandbox/handler.py:209` add `"y"`;
`apps/search_pool/handler.py:60` uses inverted "not in false set" semantics;
`apps/code_scan/handler.py:86` and `apps/code_gate/handler.py:44` treat an
empty string as the default. A model-supplied `"y"` is therefore `True` in
`git` but `False` in `api_diff`, so identical agent input changes behavior by
app.

The gap is not covered by the existing shared-coercion work: #089 is done and
its filed `proposals/_lib-requests.md:1299` request exposes only
`coerce_int(value, default, min_value, max_value, clamp)` plus
`attach_tab_update`. #122 covers JSON-string → list/dict, #131/#166 cover
string lists, #105/#106 cover caps/sanitization — none provides boolean
parsing. #089's "optional string/bool coercers as needed" is prose in a done
issue, not a requested API, and no `apps/_lib/` module implements it.

## Why it matters (vision link)

VISION.md:34 "Leverage: missing shared helpers in `apps/_lib/` that N apps
reimplement"; `COORDINATION.md:5` "Apps import only `core.app.app_manager.AppHandler`
+ `apps._lib.*`, never each other." Twelve copies of a security-adjacent
coercer (confirmation flags, enable/disable switches, debug toggles) with
divergent truth sets means a future fix — e.g. accepting `"y"` consistently or
rejecting truthy dicts — has to be applied twelve times and will silently
drift.

## Suggested fix

Gate-owned helper + app follow-up (no core edits):

1. File a request in `proposals/_lib-requests.md` for a new
   `apps/_lib/params.py` (or extend the #089 `exec_utils.py` request) with
   `as_bool(value, default=False, true_values=("1","true","yes","y","on"),
   false_values=("0","false","no","n","off")) -> bool`, preserving the
   `None`/bool/int/str/other policies at one canonical place. Gate lands the
   helper; builders may not edit `apps/_lib/` (COORDINATION.md hard rule 2).
2. Replace the local `_as_bool` definitions in the twelve listed handlers
   with the shared import, preserving each call site's current `default`
   argument where it is deliberate and noting any behavior change from the
   newly unified vocabulary in the commit.
3. Observe via `python -m cli_service.server -s` a representative boolean
   param (`confirm`/`enabled`/`debug`) in at least three apps: `"true"`,
   `"y"`, `0` and a non-string all produce the same result as before except
   where the unification intentionally changes `"y"`.

## Builder notes

Fixed locally on `build/test` (commit `fix: 181-shared-as-bool-param-coercion`).
No `apps/_lib/` edit: a byte-identical canonical `_as_bool` stand-in now lives
in all twelve handlers named above (api_diff, change_impact, code_gate,
code_scan, git, python_sandbox, regression_proof, search_pool, sqlite_query,
test_coverage_map, test_selector, toolchain_probe). Every call site keeps its
previous explicit `default`; no signature or tab result shape changed.
A scripted old-vs-new matrix over 19 values (`None`, bools, ints/floats,
`""`, true/false vocabulary words, `"y"`/`"n"`, an unknown string, list, dict)
confirmed only the intended vocabulary unification changes: `"y"` is now True
in the ten apps that used to reject it, `search_pool` no longer treats unknown
strings as True, and an empty string now resolves to the call-site default in
the five apps whose old copy mapped it to False (code_gate / code_scan /
sqlite_query already used empty->default and are unchanged). All twelve files
pass `py_compile`. Filed a `params.as_bool` request in
`proposals/_lib-requests.md` for gate to land the shared helper and replace
the local copies. Verified via `python3 tests/sim_observe.py` (exit 0) and
`python3 -m pytest tests/test_apps_file_search.py -q` (no new failures).
