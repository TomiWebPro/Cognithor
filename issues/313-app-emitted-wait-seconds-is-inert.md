# [P2] The documented `_wait_seconds` composition primitive is inert in both dispatch paths

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `VISION.md:19-21` — names `_wait_seconds` as one of the three composition primitives
  - `apps/app_requirement_explaination.md:297-308` — tells app authors to emit it and says it is "the same mechanism used by the `wait` command"
  - `apps/agent_chat/handler.py:205-210`, `apps/cron_job/handler.py:231`, `apps/reminder/handler.py:274` — live emitters
  - `core/app/app_manager.py:928-951` — `process_tab_operations` consumes only `_open_tabs` and `_update_tabs`
  - `core/agent/runner.py:169-171`, `:256-257`, `:597-665` — `wait_seconds` comes only from the brace-command parser
  - `sim_agent_service/simulator.py:277-278`, `:633`, `:988-1045` — app results go through the same `process_tab_operations`; `wait` handling is command-only

## Problem

An app that follows the documented extension contract to pause the loop gets no behavior in either production or the simulator. Three apps emit `_wait_seconds` today:

```python
# apps/agent_chat/handler.py:210
result["_wait_seconds"] = poll_wait
# apps/cron_job/handler.py:231
result["_wait_seconds"] = wait_seconds
# apps/reminder/handler.py:274
result["_wait_seconds"] = next_in
```

But no runtime code ever reads the key. `grep -rn _wait_seconds core/ sim_agent_service/` returns no matches. `AppTabManager.process_tab_operations` (`core/app/app_manager.py:928-951`) loops only over `result.get("_open_tabs", [])` and `result.get("_update_tabs", [])`, and `AgentRunner.run()` takes its `wait_seconds` solely from `_handle_commands_in_order` (`:169-171`), which sets it from the parsed `wait`/`wait_until` command (`:603`, `:653`). The simulator explicitly models `wait` commands at `:988-1045` but has no app-result branch either.

So `agent_chat.poll` renders a `wait_hint` and `wait_s=30` into its tab (`tests/sim_observe.py:2427` observes exactly that), yet the next LLM call is scheduled immediately: the composed `poll → wait → poll` loop collapses into back-to-back polls. Both paths are identically dead, so there is no drift signal to catch the omission, and the only evidence a human has is a hint string with no effect.

This is not #133 (fixed): that issue concerned `cron_job`'s *private* scheduler clone and clock-in-raw-SQL, not the shared app-result composition primitive filed in VISION.md. It is also distinct from #276 (core `AlarmScheduler`'s idle→active wake happening outside tabs) and from the `wait` command drift issues (#037, #078, #165, #189): those are all about the brace command, while this is about the app-result key that nothing consumes.

## Why it matters (vision link)

VISION.md:19-21 explicitly names `_wait_seconds` alongside `_open_tabs` and `_update_tabs` as the three primitives apps compose through to get multi-step behavior. Two of the three are honored through the shared funnel; the third is a no-op, so the promised extension-only composition of timed loops, backoff/retry (`proposals/failure_recovery/SPEC.md`), and polling is unavailable to app authors. VISION.md:35-36 — anything that cannot be observed or stepped through via the simulator is a vision break: a human rehearsing a poll sees "wait 30s" but no pause to step through.

## Suggested fix

Core-unavoidable for parity: wire `_wait_seconds` into the **shared** funnel so both paths consume it. Extend `AppTabManager.process_tab_operations` (`core/app/app_manager.py:928-951`) to read a bounded `_wait_seconds` from the app result and return a wait duration that both `core/agent/runner.py` and the simulator apply to their next-call scheduling; clamp it to the same positive limit the `wait` command uses (no negative, NaN, or unbounded values — see #037/#189). Keep the app-shaped emitters unchanged. Verify by observation, not assertion: in `python -m cli_service.server -s`, drive `agent_chat.poll` on an empty inbox, READ the context showing the wait hint, and confirm the simulated next call is actually deferred by the hinted seconds; repeat the same trace through a production `AgentRunner.run()` and confirm identical timing. Run `python3 tests/sim_observe.py` and read the full output. State explicitly that this touches frozen `core/` (per VISION.md:13) and must be done by the fix dept, not a dept builder.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.
