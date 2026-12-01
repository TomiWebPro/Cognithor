# [P1] Model-controlled `app_id` is echoed verbatim in the `__past_actions__` role label on every turn

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `core/agent/runner.py:722,735-745,754-763` — `app_id = cmd.get("app_id", "")` is never capped or type-checked, then passed as `app_id=app_id` into `record_action` on both failure branches
  - `sim_agent_service/simulator.py:564,577-587,597-606` — identical uncapped capture and persistence on the rehearsal path
  - `core/past_action/past_actions.py:75-101` — `record_action` stores `app_id` raw into a TEXT column, no bound
  - `core/past_action/past_actions.py:215-219` — renderer caps `display` to 100 chars *first*, then appends `f" [{a.app_id}]"` to `role_label` **after** the cap
  - `core/past_action/handler.py:19-38` / `core/app/app_manager.py:1125-1126` — this renderer runs on every `get_agent_context()` rebuild

## Problem

A model can supply an arbitrarily long `app_id` in an `execute` command. Both
dispatch paths accept it with no length guard and persist it unchanged as the
past action's `app_id`:

```python
# core/agent/runner.py:722,735-745
app_id = cmd.get("app_id", "")
...
err = {"error": f"App '{app_id}' is not installed or not enabled for this agent"}
self.past_actions_svc.record_action(
    agent_id, "assistant", json.dumps(err),
    app_id=app_id,            # raw, model-controlled, unbounded
    time_svc=self.time_svc,
)
```

The `__past_actions__` renderer bounds the action's *content* but not the
`app_id` suffix:

```python
# core/past_action/past_actions.py:215-219
display = a.summary if a.summary else a.content
if len(display) > 100:
    display = display[:97] + "..."          # display IS bounded
if a.app_id:
    role_label = f"{role_label} [{a.app_id}]"  # app_id is NOT — appended after the cap
...
body = f"{role_label}: {display}"
```

Sending `{"command":"execute","app_id":"AAAA…(50 KB)"}` makes both paths return
a small "not installed / no handler" error, yet durable history now holds a
50 KB `app_id`. Every later context rebuild renders
`HARNESS [AAAA…50 KB]: App '…' not found` verbatim until that row is trimmed —
a self-amplifying per-turn cost the model can repeat, and one a *fresh* agent
observing the tab also pays. The global context budget cannot help because this
text is part of the tab render itself, not a handoff payload.

## Why it matters (vision link)

`VISION.md:24-25`: "context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid on EVERY turn. Bloat is the enemy." `VISION.md:33`
names untruncated listings as a first-class waste lens. `VISION.md:7-8` makes
the rebuilt tab world the agent's whole view.

This is not already filed: done #242 bounded model-controlled `tab_label` at
*open/render* in the tab header via `_cap_tab_label`, a different field and code
path; open #247 covers simulator `apps`/`tabs` observation *content*; open #253
is about `app_id` *provenance* (present vs absent) in the role label, a drift
issue; open #199 caps/collapses only `display`. None bounds the `app_id` column
as it enters the `__past_actions__` role label.

## Suggested fix

Core change is unavoidable — the unbounded value is captured in
`core/agent/runner.py` / `sim_agent_service/simulator.py` and persisted by
`core/past_action/past_actions.py` (frozen core), not in an app dir. One session:

1. Cap `app_id` once at ingestion in both `_do_execute` paths (e.g. a shared
   `cap_app_id()` in `core/agent/command_input.py`, mirroring the `tab_label`
   cap from #242) so the stored value is bounded. Keep the full string in the
   in-turn error result if an app-shaped observer needs it.
2. Defense in depth in `past_actions.py:215-219`: truncate `a.app_id` to a small
   fixed width *before* appending it to `role_label`, so pre-existing oversized
   rows cannot re-inflate historical renders.
3. Verify by observation, not assertion: drive the oversized `app_id` execute
   through both `_dispatch` and `AgentRunner`, then READ `__past_actions__` in
   the rebuilt context. The role-label suffix must be bounded on both paths and
   byte-identical; run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

