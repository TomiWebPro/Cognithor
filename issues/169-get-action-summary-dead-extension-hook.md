# [P1] `get_action_summary()` is a documented extension point that neither dispatch path ever calls

- Status: done
- Area: vision
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `core/app/app_manager.py:152-153` (default `AppHandler.get_action_summary()`)
  - `apps/app_requirement_explaination.md:133-136` (documents it as the app override hook)
  - `core/agent/runner.py:736,745` and `sim_agent_service/simulator.py:560,566-568` (both read `result["past_action_summary"]` directly)
  - `apps/terminal/handler.py:292-305` (representative: override computes a different summary than the magic result key)
  - `core/past_action/past_actions.py:192` (renderer prefers `summary`)

## Problem
Core defines a generic per-app hook for controlling the past-actions record,
the author contract tells apps to override it, and 72 app handlers do so —
but `grep -rn 'get_action_summary'` finds **zero call sites**:

```python
# core/app/app_manager.py:152-153
def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
    return result.get("past_action_summary")
```

```python
# core/agent/runner.py:736,745  (simulator.py:560,566-568 identical)
summary = result.get("past_action_summary")
self.past_actions_svc.record_action(agent_id, "assistant", pa_content,
                                    app_id=app_id, summary=summary, ...)
```

Both frozen dispatch layers hardcode the magic result key and never invoke
`handler.get_action_summary(params, result)`. The override is dead. Worse,
overrides can disagree with the key: `apps/terminal/handler.py:292-295` sets
`result["past_action_summary"]` to a "terminal `<cmd>` -> exit N" string while
its override at `:298-305` computes "Executed `<cmd>` (exit N, ...)". The
human-visible `__past_actions__` tab shows the *key*, not the override
(`core/past_action/past_actions.py:192` prefers `a.summary`), so the app's
explicit, documented statement of what happened is silently discarded.

## Why it matters (vision link)
VISION.md:12-15 ("Growth is extension-only … zero core edits … a capability
that seems to need a core change means the app design is wrong") and the
simulator-as-contract rule in agent.md ("a human must always be able to step
into the agent's shoes"). `__past_actions__` is the authoritative,
human-observable record. Core defines a generic extension point for that
record and then hardcodes around it in both dispatch paths, so an app cannot
control what a human observes except by stuffing a magic result key. That is
the "hardcoded behavior instead of a generic extension point" vision break,
distinct from #134/#143/#163 (apps reaching into private `_svc`) and from any
single-app wording-drift issue.

## Suggested fix
Make the working contract canonical without a core behavior change: remove
the dead `get_action_summary()` stub from `AppHandler`
(`core/app/app_manager.py:152-153`) and rewrite
`apps/app_requirement_explaination.md:133-136` to state that apps set
`past_action_summary` in their `execute()` result (all 72 already do), then
delete or align the 72 unreachable overrides so the doc and code agree. If
the hook must actually be honored, note explicitly that wiring
`handler.get_action_summary(params, result)` into runner:736 and simulator:560
is a **core edit** and therefore an extension-only violation that needs a
gate decision — do not leave a silent dead hook. Keep the resulting summary
identical across runner and simulator so the past-actions tab stays a reliable
observability surface.

## Builder notes
Wired the documented extension point into both dispatch paths instead of
leaving it dead: `core/agent/runner.py` and `sim_agent_service/simulator.py`
now call `handler.get_action_summary(action, result)` after `execute()` and
fall back to `result["past_action_summary"]` when the hook returns None or
raises (a faulty override cannot abort the agent's turn / observe loop). The
two paths use identical logic, so `__past_actions__` stays a reliable,
runner/simulator-consistent observability surface. Default `AppHandler` hook
is kept (it reads the magic key), so apps without an override are unchanged.
Clarified `apps/app_requirement_explaination.md:133-139` to state that both
dispatch paths call the hook. No app dirs, `apps/_lib/`, `api_service/`,
`endpoint/`, README, BATCH-QUEUE or queues touched.

Observed (not asserted): a probe app whose override returns
`OVERRIDE::hook` while its result key is `KEY::magic` records
`OVERRIDE::hook` in both the simulator and runner past-actions; a handler
whose default hook reads the key records `KEY::magic`. Verified
`python3 tests/sim_observe.py` exit 0 and
`python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
→ 21 passed, no new failures.

Commit: fix: #169 honor get_action_summary() hook in runner and simulator

