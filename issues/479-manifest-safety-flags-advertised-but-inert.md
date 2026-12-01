# [P1] Manifest `requires_confirmation` / `timeout_seconds` are advertised in the CLI but enforced by neither dispatch path

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/git/manifest.py:73`, `apps/python_sandbox/manifest.py:58`, `apps/patch_apply/manifest.py:39` — `requires_confirmation: True`
  - 23 on-disk manifests declare `timeout_seconds`, e.g. `apps/agent_chat/manifest.py:38`, `apps/agent_mail/manifest.py:40`, `apps/memory_search/manifest.py:80`, `apps/cron_job/manifest.py:97`, `apps/reminder/manifest.py:94`, `apps/notify/manifest.py:112`
  - `apps_service/database.py:45-46,88-89,312-313` — persisted into the `apps` table and read back into `AppRecord`
  - `apps_service/models.py:26-27,44-45` — model fields
  - `api_service/routers/apps_router.py:98-99,148-149` — REST-settable via `POST`/`PUT /apps`
  - `cli_service/interactive.py:706-707` — shown to the human as a safety guarantee:
  - `apps_service/apps_service_explanation.md:21-24` — documents both fields as enforced contract (`:24` also falsely claims on-disk manifests use only basic fields)
  - `core/agent/runner.py:821-870` (`_do_execute`) — reads only `record.is_enabled` (`:837`) and `record.config` (`:850-855`), then `handler.execute(action)` at `:870`
  - `sim_agent_service/simulator.py:617-648` — identical gating/injection with no safety-flag check
  - `core/app/app_manager.py:932-956` (`process_tab_operations`) — applies returned tab ops with no gate
  - Local reimplementations instead of the manifest flag: `apps/git/handler.py:331`, `apps/python_sandbox/handler.py:323`, `apps/patch_apply/handler.py:264,339`

## Problem

The two manifest metadata fields that promise safety are stored, REST-settable
and printed in the CLI detail pane, but **no execution path reads either one**.
`grep -rn 'requires_confirmation\|timeout_seconds' core/ sim_agent_service/ apps_service/ cli_service/ --include=*.py`
returns only the DB/model/router/CLI-display sites above — zero consumers in
the runner, simulator, or tab-operation layer. Production:

```python
# core/agent/runner.py:835-870
record = self.agent_app_mgr.get_agent_app(agent_id, app_id)
if record is None or not record.is_enabled: ...          # the only gate
if record.config:
    action["_app_config"] = json.loads(record.config) ...
...
result = handler.execute(action)                         # no confirm, no deadline
```

The simulator mirrors this exactly (`simulator.py:617-648`). Consequences:

1. **False guarantee to the operator.** `cli_service/interactive.py:706-707`
   prints `Requires Confirm: Yes` and `Timeout: 30s`, and
   `apps_service_explanation.md:21-22` defines these as "ask user before
   executing" / "killed after" — but a human rehearsing in the simulator
   never sees either flag reflected in the app world or tab state. The
   documented safety contract is decorative.
2. **Three apps silently reimplement the gate in app-private code.** `git`,
   `python_sandbox` and `patch_apply` each declare
   `requires_confirmation: True` in their manifest but check a `confirm`
   field from **action params** in their own handler (with three different
   parsers; `patch_apply` needed #112/#191 just to make its own parser
   correct). The manifest flag itself never gates anything, so the logic
   cannot be reused by the next side-effecting app and is invisible to the
   harness.
3. **23 declared timeouts are inert.** No runner/simulator deadline is
   derived from `record.timeout_seconds`; a custom app registered through
   `POST /apps` with `requires_confirmation: True` / a short timeout gets
   neither behavior.

Verified not-duplicate: #226 (done) is about `run_control` / `plan_rehearsal`
hard-coded app-id effect tables failing open, not about manifest metadata;
#113 is one app's internal `pdf_reader` deadline; #112/#191 are one app's
`bool("false")` parser bug; #115 is phantom app registration. No issue file
or proposal mentions `requires_confirmation` at all.

## Why it matters (vision link)

VISION.md:26-27 requires "Safe by default: … timeouts enforced,
confirmations honored, no secrets in code", and VISION.md:31 names security
as the first audit lens. VISION.md:22-23 requires a human to be able to step
into the agent's shoes via the simulator — here the CLI advertises a safety
property the simulated agent world never demonstrates. Because the fields
live in the app record and the inert call sites are in frozen `core/` /
`sim_agent_service/`, this cannot be fully fixed inside a single app dir.

## Suggested fix

Pick one contract and make advertiser and executor agree:

1. Preferred, no frozen-core edit: treat these fields as advisory metadata —
   delete the `Requires Confirm` / `Timeout` lines at
   `cli_service/interactive.py:706-707` and rewrite
   `apps_service/apps_service_explanation.md:21-24` to say they are
   informational only, while keeping the per-app in-handler confirm gates
   that actually exist. Then the CLI stops promising an unenforced guarantee.
2. If enforcement is intended (gate decision required): add a gate-owned
   `apps/_lib/exec_guard.py` with a strict `confirm_from_params()` (the #112
   semantics) and `bounded_call(..., timeout_seconds=...)`; migrate the three
   local gates to it and stamp the decision into tab params so the simulator
   renders it. Wiring `record.requires_confirmation` /
   `record.timeout_seconds` into `runner._do_execute` and simulator
   `_dispatch` is a frozen-core / sim change — say so explicitly and get the
   gate's approval rather than editing core unilaterally.

Verify by observation, not assertion: drive `git`/`python_sandbox` in
`python -m cli_service.server -s` with and without `confirm`, read the tab and
past-action lines, and confirm the CLI detail pane agrees with what the
agent world actually did. No wording snapshots.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.
