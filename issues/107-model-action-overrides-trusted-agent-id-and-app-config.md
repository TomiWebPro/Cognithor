# [P0] Model-controlled `execute` action overrides trusted `agent_id` and `_app_config`, defeating every app guard

- Status: done
- Area: security
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `core/agent/runner.py:724` (`action = cmd.get("action", cmd.get("params", {}))`), `:728` (`action.setdefault("agent_id", agent_id)`), `:733-751` (install/enable gate + `action.setdefault("_app_config", config)` at `:749`), `:766` (`handler.execute(action)`)
  - `sim_agent_service/simulator.py:472,475-476,482-499,512` (same pattern on the simulator path)
  - `apps/fetch_url/handler.py:96-97` (`_validate_destination` returns `None` immediately when host is allowlisted), `:321-322` (reads `params["_app_config"]["allowed_hosts"]`)
  - `apps/_lib/path_guard.py:44-48` (`get_allowed_roots` reads `fs_allow_roots`/`allowed_roots` from app config)
  - `apps/notify/handler.py:358,280`; `apps/reminder/handler.py:400-401`; `apps/cron_job/handler.py:366-367` (stores keyed solely on `params["agent_id"]`)

## Problem

The `execute` action dict comes straight from brace-parsed model text. Harness-owned keys are injected with `dict.setdefault`, so if the model supplies them the trusted value is silently **not** applied. Nothing strips underscore-prefixed or reserved keys from the model dict. Three concrete escalations, all reachable from one normal `execute` command:

1. SSRF guard bypass — `_validate_destination` returns `None` (valid) as soon as the host matches the allowlist (`fetch_url/handler.py:96-97`):
   ```json
   {"command":"execute","app_id":"fetch_url","action":{
     "url":"http://127.0.0.1:44423/secret",
     "_app_config":{"allowed_hosts":["127.0.0.1"]}}}
   ```
   The injected `_app_config` survives `setdefault` at `runner.py:749` and is read at `fetch_url/handler.py:321-322`; the private destination is fetched. Same for `http_api`, `feed_reader`, `notify` (`allow_private:true` at `notify/handler.py:280`).
2. Filesystem jail bypass — `path_guard.get_allowed_roots` reads `allowed_roots` from the same injected config (`path_guard.py:44-48`), so `{"filePath":"/etc/hostname","_app_config":{"allowed_roots":["/"]}}` defeats issues #013/#079 across all FS apps.
3. Cross-agent data access — `agent_id` is spoofable the same way; `notify`/`reminder`/`cron_job` key their stores solely on `params["agent_id"]`, so one agent can list/flush/clear another agent's outbox, reminders or jobs.

Both dispatch paths are affected, so this is a security hole and a simulator/runner parity issue at once.

## Why it matters (vision link)

VISION.md:26-27 "Safe by default: `terminal` jailed, network calls capped, timeouts enforced, confirmations honored, no secrets in code" and the security lens at VISION.md:31. Every hardened guard (#054, #013, #079, #100) becomes opt-out for the very actor it constrains. `agent.md:39-43` requires both paths to behave identically.

## Suggested fix

Core/dispatch change is unavoidable (injection happens in `runner.py:_do_execute` and the simulator execute branch). In both: after obtaining the model dict, **strip** reserved keys (`agent_id`, `_tab_label`, `_app_config`, and any `_`-prefixed key) before assigning harness values with plain `=` — not `setdefault`. Keep the install/enable gate keyed on the harness `agent_id`. Change both in lockstep. Add a `tests/sim_observe.py` probe asserting an injected `_app_config.allowed_hosts` cannot make `fetch_url` reach loopback.

## Builder notes
- Fix dept run (build/fix), synced with `git merge main` first (clean fast-forward, no conflicts). Did NOT work the three older open P0s: #088 (net-owned `apps/fetch_url/handler.py`), #095 (fs-owned `apps/sqlite_query/handler.py`) and #099 (dev-owned `apps/python_sandbox/handler.py`) — their suggested fixes live entirely in dept-owned app dirs, forbidden by the hard single-writer rule (COORDINATION.md hard rules 4/23). #107 is the oldest open P0 whose fix is outside any dept-owned app dir. Core/dispatch change is unavoidable (the issue says so): the spoofed keys are injected in `core/agent/runner.py:_do_execute` and the simulator `execute` branch, not in an app. No dept-owned app dir or `apps/_lib/` touched.
- Added `strip_reserved_action_keys()` (+ `RESERVED_ACTION_KEYS`) to `core/agent/command_input.py` — the module both dispatch paths already share for the simulator-as-contract normalizations. It drops `agent_id` and every `_`-prefixed key (covering `_tab_label`, `_app_config`, and any other harness-owned key) from the model-supplied action, returning a copy. Centralizing it here keeps the two paths from drifting (agent.md rule 3).
- Both `AgentRunner._do_execute` and the simulator `execute` branch now call the shared sanitizer and assign trusted values with plain `=` instead of `setdefault`: `agent_id` always, `_tab_label` when a label is given, `_app_config` from the per-agent installed config. The install/enable gate is unchanged and still keyed on the harness `agent_id`. All three escalations (SSRF guard bypass, FS-jail bypass, cross-agent store access) are closed at the single injection choke point shared by simulator and production.
- Added an issue-#107 observation step to `tests/sim_observe.py`: a capture handler drive both paths with a spoofed action (`agent_id`, `_app_config.allowed_hosts`, `_tab_label`, an arbitrary `_evil` key, plus a benign key) and reads the exact dict that reaches `execute()`.
- Verified: `python3 tests/sim_observe.py` exit 0, full session healthy, `OBSERVE SESSION COMPLETE`. Observed `### #107 simulator action: agent_id='Q2ga61' _app_config={'marker': 'trusted-config'} _tab_label='TrustedLabel' _evil_present=False benign='kept'` and the identical `### #107 runner action: ...` line — the spoofed `agent_id` was replaced by the trusted one, the injected `allowed_hosts` config replaced by the per-agent config, the spoofed tab label replaced, `_evil` stripped, benign key preserved, on BOTH paths. The existing `stage_digest no source` probe also flipped to `success=True` as expected (spoofed empty `agent_id` now correctly overridden).
- Commit: `fix: #107 strip model-supplied harness keys from execute actions`.

