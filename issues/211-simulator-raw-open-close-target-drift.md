# [P0] Simulator accepts `_raw` as the open/close target; AgentRunner ignores it (drift)

- Status: done
- Area: drift
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `sim_agent_service/simulator.py:234` (`app_id = args.get("app_id") or args.get("_raw")`)
  - `sim_agent_service/simulator.py:264` (`tab_id = args.get("tab_id") or args.get("_raw", "").strip()`)
  - `core/agent/runner.py:833` (`app_id = cmd.get("app_id", "")` in `_do_open_app`)
  - `core/agent/runner.py:872` (`tab_id = cmd.get("tab_id", "")` in `_do_close_tab`)
  - `core/agent/command_input.py` (shared input-normalizer introduced by #101 — does not cover `_raw`)
  - `tests/test_core_parity_input_fallback_smoke.py:113-157` (two `xfail` probes pinning this drift)

## Problem

The simulator falls back to the `_raw` field when the target key is absent;
production reads only the named key:

```python
# simulator.py:234
app_id = args.get("app_id") or args.get("_raw")
# runner.py:833
app_id = cmd.get("app_id", "")
```

Reproduce with `{"command": "open", "_raw": "list_directory"}` on both paths:
the simulator opens a tab and shows an `open` result; the runner passes
`app_id=""` to `open_app`, records only an error past action, and opens nothing.
The same holds for `{"command": "close", "_raw": <tab_id>}`: the simulator
closes the tab, production leaves it open. The divergence is silent in the
sense that the two paths report different state, not an error the human can
attribute to one path's extra fallback.

Issue #101 unified three simulator-only input forms (bare keys, shortcut-key
objects, command aliases) into `core/agent/command_input.py`, but this `_raw`
target fallback was left behind; the parity smoke suite already contains two
non-strict `xfail` tests (`test_open_by_raw_fallback_same_tabs`,
`test_close_by_raw_fallback_same_tabs`) documenting it. No existing issue
covers the `_raw` target field.

## Why it matters (vision link)

agent.md:38-43 makes the simulator the contract: `_dispatch` must accept
exactly what `AgentRunner` accepts, and drift is explicitly a P0 bug.
VISION.md:32 names "Drift: simulator vs production `AgentRunner` accepting
different things." A human rehearsing an open/close in the simulator sees tab
state that production will not create/destroy, so they cannot step into the
agent's shoes (VISION.md:22-23).

## Suggested fix

Add one small helper to `core/agent/command_input.py` (already the shared
normalizer, so no new module): e.g. `target_from_raw(args, key)` returning
`args.get(key) or args.get("_raw")`, with the same stripping for `close`. Call
it from both `simulator._handle_open`/`_handle_close` and
`AgentRunner._do_open_app`/`_do_close_tab`, so the fallback lives in one place
and both paths accept identical input. Then flip the two `xfail` markers in
`tests/test_core_parity_input_fallback_smoke.py` to strict passing tests and
run `python3 tests/sim_observe.py`, reading the output to confirm both paths
open and close the same tab.

## Builder notes

Fix-dept run on `build/test`, second (and last, per "max 2 issues") issue of
the run. All candidate issues in the run prompt were already `done`, as were
the other P2/shared-helper items; #197 (lowest-numbered open issue needing a
shared helper) and then #211 (next one) were taken in that order, following
the precedent in #229. Working tree was clean before this issue; no
`apps/_lib/`, dept-owned app dir, README.md, BATCH-QUEUE.md or `queues/` edit.

Shared helper (step 1 of suggested fix):
- `core/agent/command_input.py`: added `target_from_raw(args, key, *, default="")`
  — the single resolver for a command target from its named key with the
  simulator's historical `_raw` fallback. The named key always wins and is
  never stripped; only the `_raw` fallback is stripped, preserving the old
  close behavior. `default` preserves each path's original missing-target
  value (simulator open used `None`, the other callers used `""`).
- `sim_agent_service/simulator.py`: `_handle_open` / `_handle_close` now call
  the helper in place of their inline `or args.get("_raw")` expressions.
- `core/agent/runner.py`: `_do_open_app` / `_do_close_tab` now call the same
  helper, so `{"command":"open","_raw":"<app>"}` and
  `{"command":"close","_raw":"<tab id>"}` change tabs in production exactly as
  they do in rehearsal. Past-action recording, result shapes and the
  harness-key stripping from #146/#107 are untouched.

Drift guards (suggested fix's last step): removed the two non-strict xfail
markers from `tests/test_core_parity_input_fallback_smoke.py`; the `_raw` open
and close cases are now ordinary passing parity tests on observed tab state.

Observation: driving both paths with `_raw`-only open/close now yields the same
open-app-id list on each (previously the simulator opened/closed and the
runner did not); named-key controls remain unchanged.

Verification (observe, don't assert):
- `python3 tests/sim_observe.py` → EXIT=0; full observe session and
  `OBSERVE SESSION COMPLETE` unchanged.
- `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed (baseline
  3 passed) — no new failures.
- `python3 -m pytest tests/test_core_parity_input_fallback_smoke.py -q` → 4
  passed (both former xfails now pass strictly).
- Broader parity subset (`test_core_command_set_parity`,
  `test_core_parity_rejected_payload_smoke`,
  `test_core_parity_rejected_trace_hardening_smoke`,
  `test_core_parity_cross_input_smoke`, `test_core_parity_residual_state_smoke`,
  `test_core_parity_wait_time_type`) → 77 passed, 11 xfailed.
- A full `python3 -m pytest -q` run of all 989 tests was started but exceeded
  the 10-minute command timeout; no failures were observed before timeout.

Code fix + this status flip are one commit: `fix: 211 simulator raw open close target drift`.

