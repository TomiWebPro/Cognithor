# [P1] `__context_window__` tab reports token usage excluding its own rendered text

- Status: open
- Area: vision
- Found: 2026-11-16 by cognithor-audit
- App/core paths:
  - `core/app/app_manager.py:528-575`

## Problem
When building agent context, `get_agent_context()` computes the context-window usage from all other tab sections and then appends the `__context_window__` tab afterward, so the reported `used_tokens` does not include the tokens consumed by the context-window tab itself.

Concrete flow in `core/app/app_manager.py`:
- Other tab sections are formatted into `sections` and joined as `context_without_cw` (`547-554`).
- Token count is computed as `used_tokens = _count_tokens(context_without_cw)` and written to the CW tab params, then the CW interface is regenerated and appended (`556-575`).
- The final returned context therefore contains the CW section, but its displayed `Tokens: ...` value was calculated before that section existed.

This makes the system's own observability tab systematically under-report usage (small but consistent bias), which is misleading when a human or agent relies on it to judge available budget.

## Why it matters (vision link)
VISION.md: "Every app human-drivable through the simulator (`python main.py -s`): a human must always be able to step into the agent's shoes" and "Lean and fast: context is rebuilt every turn..." with accurate, observable state. Area 5 (vision breaks): "anything unobservable via the simulator" / inaccurate system state presentation reduces trust in what the agent sees and in turn-budget decisions.

## Suggested fix
In one session, make the reported usage reflect the actual assembled context:
1. In `AppTabManager.get_agent_context()` (`core/app/app_manager.py`), compute an initial CW interface/value from `context_without_cw`, then recompute `used_tokens` including the finalized CW section (or iteratively adjust once) so the stored/displayed count matches the returned string.
2. Avoid extra bloat/work: perform at most one lightweight recalculation/refresh for the CW tab per context build (do not trigger full extra `refresh_interfaces()` passes).
3. Verify by observing in `python main.py -s` with `__context_window__` visible that `Tokens` changes appropriately when CW content is included and remains stable across repeated context renders without side effects.

## Builder notes
(leave empty; builder fills in what it did + commit)
