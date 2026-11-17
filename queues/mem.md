# Queue: mem (memory, time & automation)
Owned app_ids: memory_search, cron_job, reminder, notify.
- [ ] memory_search — FTS over notes/diary/past_actions; today notes expire by counter, diary has no search
- [ ] cron_job — recurring tasks on AlarmService/AlarmScheduler (one-shot alarms exist, recurrence doesn't)
- [ ] reminder — thin UX over alarms (`in: 10m` parsing)
- [ ] notify — webhook/SMTP outbox; config_schema holds URL/key; lets wait/alarm results leave the box
