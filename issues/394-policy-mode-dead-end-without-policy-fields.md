# [P2] plan_rehearsal policy mode dead-ends when no policy fields are supplied

- Status: done
- Area: leverage
- Found: 2026-11-26 by cognithor-app-audit-b (plan_rehearsal review)
- App/core paths:
  - `apps/plan_rehearsal/handler.py:559-561` (`_policy_input` returns None → generic `_fail`)
  - `apps/plan_rehearsal/handler.py:467-473,502-512` (`_clean_policy` / `_policy_input` need a key from `_POLICY_KEYS`)
  - `apps/plan_rehearsal/handler.py:47-50` (the six accepted policy keys)
  - `apps/plan_rehearsal/handler.py:687-688` (the only example in the empty tab is readiness-shaped)
  - `apps/plan_rehearsal/manifest.py:17,27-28` (`mode` enum advertises policy; `policies_state` / `opts_json` carry the fields)

## Problem
With a valid `steps` list and `mode:"policy"` but no policy fields in
`opts_json` or `policies_state`, `_policy_input` returns `None` and execute
fails with an error that names neither the parameter that must carry the fields
nor any accepted field name. The empty tab shows only a readiness example, so
a small model following its only affordance has no recovery path. Measured on
this revision with the real handler:

```python
h = PlanRehearsalHandler()
steps = [{"label": "g", "app_id": "git", "op": "commit"}]
h.execute({"mode": "policy", "steps": steps})
# success=False, error='policy must be a JSON object of policy fields.', report=''
h.execute({"mode": "policy", "steps": steps, "opts_json": "{}"})
# identical failure
h.execute({"mode": "policy", "steps": steps,
           "opts_json": '{"deny_apps":["git"]}'})
# success=True, permitted=False, permits=[{...decision:'denied'...}]
# (same shape as tests/sim_observe.py:4276-4280)
```

One of the three advertised modes (`manifest.py:17` enum) is therefore
effectively undiscoverable from the agent's only surface — its tab and error
messages. `dryrun` has the same tab gap (`samples_json`/`schema_json` are never
hinted), but it degrades to "unresolved token" findings rather than a dead end.

## Why it matters (vision link)
VISION.md:5-7 requires brace-parsed tabs to be drivable by ANY model,
including small local ones with no tool-use API. VISION.md:24-25 requires that
fixes not add per-turn context: a new line in `generate_interface()` is paid on
EVERY turn, while a one-shot error message is free until the failure occurs.

## Suggested fix
Change the `_fail` call at `apps/plan_rehearsal/handler.py:561` to an actionable
message, e.g.:

```python
return _fail("policy", agent_id,
    "policy mode needs policy fields in opts_json (deny_apps, "
    "require_confirm_apps, allow_depts, max_external_effects, "
    "require_confirm_for_irreversible, strict_unknown) or a policies_state snapshot.")
```

Optionally mirror the same hint in the existing failure rendering at
`:628-632`, which is also one-shot. Do not add a line to
`generate_interface()`; no core change is needed. A one-line addition to
`tests/test_apps_plan_rehearsal.py` asserting the error names `opts_json` keeps
it from regressing.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

