# [P1] Simulator `input` path drops `show_notes`/`show_diary` flags, showing tabs production hides

- Status: done
- Area: vision
- Found: 2026-11-17 by cognithor-audit (run #096)
- App/core paths:
  - `sim_agent_service/simulator.py:226-241` (`_handle_input` gathers `scw/cw/acc/st` but **not** `show_notes`/`show_diary`)
  - `sim_agent_service/simulator.py:367-373,375-390` (`_dispatch._ctx()` correctly gathers `sn`/`sd` and passes them)
  - `core/agent/runner.py:83-85` (production honors `getattr(agent, "show_notes"/"show_diary", True)`)
  - `core/app/app_manager.py:330-338,382-389` (`ensure_persistent_tabs` hides `__notes__`/`__diary__` per those flags)

## Problem

The simulator builds context through two different helpers with different flag coverage.

`_dispatch._ctx()` (the per-command context) collects and forwards all visibility flags:

```python
sn = getattr(agent, "show_notes", True) if agent else True
sd = getattr(agent, "show_diary", True) if agent else True
...
return _context(..., show_notes=sn, show_diary=sd, show_time=st, ...)
```

But `_handle_input` — the path used whenever a human/agent submits plain text or `{"input": "..."}` to mean "this is what the agent hears" (`_dispatch` line 443-452) — gathers only a subset:

```python
max_pa = getattr(agent, "max_past_actions", 15) if agent else 15
scw = getattr(agent, "show_context_window", False) if agent else False
cw = getattr(agent, "context_window", 4096) if agent else 4096
acc = getattr(agent, "agent_can_change_max_past_actions", False) if agent else False
st = getattr(agent, "show_time", True) if agent else True

ctx = _context(
    agent_id, app_tab_mgr,
    max_past_actions=max_pa, show_context_window=scw, context_window=cw,
    agent_can_change_max_past_actions=acc, show_time=st, ...
)
```

`_context` defaults `show_notes=True, show_diary=True`, so the `input` path always renders `__notes__` and `__diary__` tabs. Production `AgentRunner` passes the agent's real `show_notes`/`show_diary`, and `ensure_persistent_tabs` creates or deletes those tabs accordingly. For an agent configured with either flag false, the simulator's primary "what does the agent see" view is therefore wrong: it exposes memory tiers the real agent never receives, and the returned `combined_payload` (`ctx + content`, lines 243-250) leaks them into the simulated prompt.

## Why it matters (vision link)

`VISION.md`: "Every app human-drivable through the simulator ... a human must always be able to step into the agent's shoes." `agent.md`: "The simulator is the contract." Simulating agent input is the core human-simulation loop; showing tabs production hides makes observation misleading and wastes context/tokens (the extra notes/diary sections are paid in the rebuilt context). Note this is not the same as #048 (diary tab content unbounded) or #087 (`context` command records full context in past actions) — this is a flag-propagation omission specific to `_handle_input`.

## Suggested fix

One session, simulator-only (no core change):

1. In `_handle_input`, gather `sn`/`sd` from the agent exactly as `_dispatch._ctx()` does and pass `show_notes=sn, show_diary=sd` into `_context`.
2. Eliminate the duplicate flag-gathering entirely: have `_handle_input` call the same `_ctx()` closure used by dispatch (or a module-level `build_context(agent, ...)` shared by both), so future flag additions cannot drift between the two paths. Keep the `agent_mgr.save_agent_context` behavior intact.
3. (Inventive, nobody asked for) Add a compact `hidden_tabs` marker to the `input` result payload (e.g. `{"hidden_tabs": ["__notes__", "__diary__"]}`) derived from the resolved flags, so a human in `python main.py -s` can immediately see *why* the context looks the way it does without inspecting agent config — zero extra tokens in the context itself.
4. Observe via `python main.py -s` (or `tests/sim_observe.py`): with an agent whose `show_notes=false`, submit a plain input and confirm no `__notes__` tab appears; repeat for `show_diary=false`; confirm a default agent still shows both.

## Builder notes
Simulator-only fix — no core, no `apps/`, no `apps/_lib/`, no dept-owned app dirs touched.

What changed in `sim_agent_service/simulator.py`:
- Added module-level `_context_kwargs_from_agent(agent)`: the single place that resolves every context-visibility flag (`max_past_actions`, `show_context_window`, `context_window`, `agent_can_change_max_past_actions`, `show_notes`, `show_diary`, `show_time`) from the agent, with defaults mirroring production `AgentRunner` and `clamp_max_past_actions` on the count.
- `_handle_input()` (the plain-text / `{"input": ...}` path) now builds its context through that shared helper, so it honours `show_notes`/`show_diary` exactly like dispatch and production. Previously it gathered only `scw/cw/acc/st` and let `_context()` default notes/diary to True, showing tabs a configured agent never receives.
- `_dispatch._ctx()` also uses the shared helper and re-resolves the flags on each call, so config-command updates still apply and adding a future flag cannot drift between the two context paths.
- Added a bounded `hidden_tabs` marker to the `input` result payload (`__notes__`/`__diary__` when hidden) so a human in the simulator sees why the context differs — no content leaked, no extra tokens in the rebuilt context.

Verification (observe, don't assert):
- Targeted simulator observation across four agents: default -> `hidden_tabs=[]`, `[Notes]`/`[Diary]` both present; `show_notes=false` -> `hidden_tabs=['__notes__']`, `[Notes]` absent; `show_diary=false` -> `hidden_tabs=['__diary__']`, `[Diary]` absent; both false -> both absent and both markers present. Matches production visibility.
- `python3 tests/sim_observe.py` -> exit 0, full session read, ends `OBSERVE SESSION COMPLETE — read the above as the agent would.` No new errors.
- `python3 -m pytest tests/test_apps_file_search.py -q` -> 1 failed, 2 passed. The sole failure is the known baseline `test_open_execute_and_matches` (open-interface expectation); no new failures vs baseline.

Commit: `fix: 096-simulator-input-ignores-note-diary-visibility` — hash `df07f89` (code fix); status flip recorded in the follow-up `fix: 096 flip status and builder notes` commit.
