# Queue: mem (memory, time & automation)
Owned app_ids: task_board, memory_search, cron_job, reminder, notify.
- [ ] task_board — per-agent checklist held in tab state; cross-turn plan/progress for multi-app composition (proposal: proposals/task_board/SPEC.md); rank first — cheap planning layer shared by all loops
- [x] memory_search — FTS over notes/diary/past_actions; today notes expire by counter, diary has no search
  - Built: `apps/memory_search/`. Case-insensitive multi-term (AND) search across all three tiers, agent-scoped, snippet + result caps, per-agent config (max_results/snippet_chars/tiers); result reflected into the tab via `_update_tabs` when opened with a tab_label. Verified open→execute→READ context in `tests/sim_observe.py` (seeded note + diary, query "zebra" -> matches in notes and diary tiers shown in tab).
- [x] cron_job — recurring tasks on AlarmService/AlarmScheduler (one-shot alarms exist, recurrence doesn't)
  - Built: `apps/cron_job/`. Extension-only recurrence: capped per-agent job store, interval parsing (30s/5m/2h/1d/int), agent-clock next-run math, `check` fires due jobs (bounded), surfaces them as tabs via `_open_tabs` and emits a capped `_wait_seconds` hint. Verified open→create→check→READ context in `tests/sim_observe.py` (1s job fired, next-in computed, fired tab visible).
  - Caveat: cannot wake a sleeping agent (no core scheduler hook). Recurrence is turn-driven; a real recurring-alarm integration is requested in `proposals/_lib-requests.md`.
- [ ] reminder — thin UX over alarms (`in: 10m` parsing)
- [ ] notify — webhook/SMTP outbox; config_schema holds URL/key; lets wait/alarm results leave the box

## Build notes
- Both built apps reach the agent-scoped DB handle via the injected `AppHandlerContext` (duck-typed, no core import beyond `AppHandler`). Clean `ctx.get_memory_tiers()` / `ctx.agent_now()` / recurring-alarm helpers requested in `proposals/_lib-requests.md` (gate owns `_lib/`).
- `generate_interface()` for both uses `apps/_lib/interface.py` helpers and caps output at ~50 lines.
- Next up (top-down): `reminder`, then `notify`.
