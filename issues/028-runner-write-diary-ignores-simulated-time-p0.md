# [P0] `AgentRunner` writes diary entries without simulated `time_svc` (drifts from simulator/agent time)

- Status: done
- Area: drift
- Found: 2026-11-16 by cognithor-audit
- App/core paths:
  - `core/agent/runner.py:17-38` (`AgentRunner.__init__` stores no `time_svc`)
  - `core/agent/runner.py:280-292` (`_handle_notes_diary_commands` `write_diary` branch)
  - `sim_agent_service/simulator.py:115-136,308-333,632-644` (simulator initializes and passes `time_svc`)
  - `core/diary/diary_service.py:56-58,60-93` (`_today`/`append_diary` use `time_svc.now()` when provided, else UTC real time)

## Problem
Production command handling for `write_diary` does not use the agent's simulated time service, so diary dating can diverge from the simulator and from the agent's own clock.

`AgentRunner` never accepts or stores a `time_svc`:

```python
# core/agent/runner.py:17-38
class AgentRunner:
    def __init__(
        self,
        app_tab_mgr: AppTabManager,
        endpoint_mgr: EndpointManager,
        agent_mgr: AgentManager,
        past_actions_svc: Optional[PastActionsService] = None,
        notes_handler: Optional = None,
        diary_svc: Optional = None,
        notes_manager: Optional = None,
        alarm_svc: Optional = None,
        agent_app_mgr: Optional[AgentAppManager] = None,
    ):
        ...
```

But the `write_diary` path looks it up dynamically and always falls back to `None`:

```python
# core/agent/runner.py:280-292
match = diary_pattern.search(response)
if match and self.diary_svc is not None:
    content = match.group(1)
    from core.time import TimeService
    time_svc = getattr(self, "_time_svc", None)
    self.diary_svc.append_diary(agent_id, content, time_svc=time_svc)
```

`DiaryService.append_diary` selects the entry date from `time_svc.now()` when provided (`core/diary/diary_service.py:56-58,66-93`); otherwise it uses real UTC now. The simulator initializes `TimeService` and consistently passes it for diary writes (`sim_agent_service/simulator.py:115-136,308,636-644`), so the same logical agent action can be recorded under different dates/timelines depending on harness path when simulated time differs from wall-clock time.

## Why it matters (vision link)
`VISION.md` states "Time is simulated (agent-own clock + alarms)... Time is cognition here, not external cron." and `agent.md` requires "The simulator is the contract. `sim_agent_service/simulator.py` `_dispatch` must always accept exactly what production `AgentRunner` accepts..." so a human can step into the agent's shoes. Diary entries dated by the wrong clock break temporal coherence, observability, and parity between production and simulator sessions.

## Suggested fix
Wire `time_svc` through the production path end-to-end: add an optional `time_svc` parameter to `AgentRunner.__init__` and store it (e.g. `self.time_svc`), then pass `self.time_svc` into `self.diary_svc.append_diary(...)` in `_handle_notes_diary_commands`. Update production runner construction sites to supply the same `TimeService` instance used by alarms/tabs/context so diary, alarms, and time tab share one clock. Keep simulator behavior unchanged except aligning any naming if desired. Verify by observing a simulator session with a non-real/offset agent time where `write_diary` records the agent-time date (and confirm production runner path uses the same supplied service) rather than wall-clock UTC.

## Builder notes
- Wired simulated time into production runner: `AgentRunner.__init__` now accepts optional `time_svc` and stores `self.time_svc`; `_handle_notes_diary_commands` `write_diary` now calls `self.diary_svc.append_diary(..., time_svc=self.time_svc)` (removed dynamic `_time_svc` fallback/import). No production `AgentRunner(...)` construction sites exist in-repo currently (`agents/` empty), so there were none to update; future callers can pass the shared `TimeService`.
- Observation: `python3 tests/sim_observe.py` completed successfully (full scripted human-simulation session read end-to-end). Targeted observe with temp services + `TimeService` set to agent epoch `2099-01-02T12:00:00+00:00` showed `agent time now: 2099-01-02` and simulator `write_diary` dispatch recorded diary date `['2099-01-02']` (agent clock, not wall clock), confirming the diary path respects supplied simulated time. The runner now uses the same `time_svc` instance/pattern as simulator when provided.
