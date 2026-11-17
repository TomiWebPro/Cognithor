# Queue: mem (memory, time & automation)
Owned app_ids: task_board, memory_search, cron_job, reminder, notify.
- [ ] task_board — per-agent checklist held in tab state; cross-turn plan/progress for multi-app composition (proposal: proposals/task_board/SPEC.md); rank first — cheap planning layer shared by all loops
- [ ] memory_search — FTS over notes/diary/past_actions; today notes expire by counter, diary has no search
- [ ] cron_job — recurring tasks on AlarmService/AlarmScheduler (one-shot alarms exist, recurrence doesn't)
- [ ] reminder — thin UX over alarms (`in: 10m` parsing)
- [ ] notify — webhook/SMTP outbox; config_schema holds URL/key; lets wait/alarm results leave the box
