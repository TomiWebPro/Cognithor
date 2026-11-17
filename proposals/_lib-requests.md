# Shared helper requests (gate owns `apps/_lib/`)

Filed by dept/mem while building `memory_search` and `cron_job`. Both are
extension-only apps that currently have to duck-type the agent-scoped DB handle
off the injected `AppHandlerContext` (`ctx._agent_app_mgr._svc`) because no
supported helper exposes it. That couples apps to core internals and is brittle.

## 1. `apps._lib.memory` — read an agent's memory tiers

Requested by: `memory_search`.

Need: a helper that, given `agent_id` and an optional service handle, returns
the three built-in memory tiers for that agent (temporal notes, append-only
diary, rolling past actions) as capped, plain dict rows. Something like:

```python
read_memory_tiers(agent_id, tiers=("notes", "diary", "past_actions"),
                  per_tier_cap=100) -> dict[str, list[dict]]
```

Why: FTS over notes/diary/past_actions is a cross-app need (memory_search,
reminder, notify, ideate). Notes expire by interaction counter and the diary
tab has no search of its own, so an app-level search tier is the natural home.
Without it, each app re-implements SQL against core-owned table names.

Preferred owner: gate adds `apps/_lib/memory.py` and a controlled
`AppHandlerContext.get_memory_tiers(agent_id, ...)` method (core change owned by
gate), then `memory_search` drops its private `svc` access.

## 2. `apps._lib.schedule` — agent clock + recurring job store

Requested by: `cron_job` (and future `reminder`).

Need:
- `agent_now(agent_id) -> datetime` derived from `time_config` (agent epoch +
  elapsed real time × ratio), so apps need not duplicate `TimeService.now()`.
- A small capped job-store helper (create/list/cancel/due-jobs + next-run math)
  backed by a shared table, or a controlled `AppHandlerContext` API to schedule
  a recurring alarm on `AlarmService`/`AlarmScheduler`.

Why: recurrence is genuinely missing from core (only one-shot alarms exist).
Today `cron_job` owns its own `app_cron_jobs` table and is driven by agent turns
with an `_wait_seconds` hint; it cannot wake a sleeping agent the way a real
scheduler can. A shared recurring-alarm helper would let `cron_job` and
`reminder` delegate instead of duplicating recurrence logic.

Preferred owner: gate (core `AppHandlerContext` + `apps/_lib/schedule.py`).

## 3. `apps._lib.outbox` (preview, not yet built)

Requested by: future `notify` app. Need a capped webhook/SMTP outbox helper so
`notify` (and `reminder`) can deliver alarm/wait results out of the box without
each app re-implementing HTTP/SMTP with timeouts and caps.
