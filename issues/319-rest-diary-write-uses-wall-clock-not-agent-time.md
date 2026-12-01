# [P1] REST diary writes stamp wall-clock UTC date instead of the agent's simulated clock

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `api_service/routers/diary_router.py:13-14,21-35` — `_get_diary_svc` is the only service dependency; `result = diary_svc.append_diary(agent_id, content)` at `:35` passes no `time_svc`.
  - `core/diary/diary_service.py:47-58` — `_today(time_svc=None)` falls back to `datetime.datetime.now(datetime.timezone.utc)`; `append_diary` uses that date as the `UNIQUE(agent_id, date)` key (`:34-42,61-77`).
  - `core/agent/runner.py:484-488` — the dispatch path passes `time_svc=self.time_svc`.
  - `sim_agent_service/simulator.py:861` — the simulator path passes `time_svc=time_svc`.
  - `core/diary/diary_handler.py:20-30` — the `__diary__` tab renders `_today(time_svc=self._time_svc)`, so only agent-time entries appear under "Today".
  - `api_service/main.py:86,94` — `app.state.time_svc` already exists and is already handed to `DiaryHandler`; the POST route simply never uses it.

## Problem

The two agent-facing writers use the simulated clock, but the REST writer silently uses real UTC:

```python
# core/agent/runner.py:487-488
result = self.diary_svc.append_diary(agent_id, str(content), time_svc=self.time_svc)
# sim_agent_service/simulator.py:861
result = diary_svc.append_diary(agent_id, str(content), time_svc=time_svc)
# api_service/routers/diary_router.py:35
result = diary_svc.append_diary(agent_id, content)   # no time_svc -> real UTC
```

With an agent epoch shifted to e.g. `2099-01-02`, a `write_diary` command stores the entry under `2099-01-02` and it appears in the `__diary__` "Today" section. The same content POSTed to `/agents/{id}/diary` is filed under `2026-11-25`, is not present in the "Today" view, and cannot be reached by any simulator command. Worse, because the date column is `UNIQUE(agent_id, date)`, the REST writer appends to the *real-UTC* day's entry while the agent writes to the *agent-UTC* day's entry — two disjoint memories for one agent. Nothing in the response (`{"success", "date", "type", "past_action_summary"}`) signals the date is off-clock.

This is a distinct call site from the ones already fixed: #028 wired `time_svc` into `AgentRunner` only, #118 covers simulator parameter coercion, and #315 covers REST *read* previews. None names the POST route's date decision.

## Why it matters (vision link)

`VISION.md:6-8` — time is simulated (agent-own clock + alarms) and is "cognition here, not external cron". `VISION.md:22-23` — a human must always be able to step into the agent's shoes via the simulator; an entry the simulator can neither show nor reproduce breaks that. `VISION.md:10-15` — the one rule is zero core edits for new capability, but here the contract (pass the shared `TimeService`) already exists in both dispatch paths; the REST route just opts out, so the fix restores the existing contract rather than adding a new one.

## Suggested fix

App-shaped / frozen-`api_service` exception (same as #310), one session: add a `_get_time_svc(request) -> TimeService` dependency in `api_service/routers/diary_router.py` returning `request.app.state.time_svc` (already created at `api_service/main.py:86`), and call `diary_svc.append_diary(agent_id, content, time_svc=time_svc)` at `:35`. Optionally make `DiaryService.append_diary` require `time_svc` (drop the real-UTC fallback) so every writer must supply a clock and the contract cannot be bypassed again. Verify by observation: set agent epoch to 2099 in `python -m cli_service.server -s`, write the same text via a dispatch `write_diary` and via the REST route, and confirm both land on the 2099 date and render in the `__diary__` "Today" tab. Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.
