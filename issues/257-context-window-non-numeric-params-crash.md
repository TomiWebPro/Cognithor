# [P2] Non-numeric `__context_window__` params crash every context rebuild on both paths

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `core/context_window/handler.py:14-19` — `used_tokens / max_tokens` computed on raw stored params, no coercion
  - `core/app/app_manager.py:1125-1126` — `get_agent_context` calls `refresh_interfaces` before the integer values are written (`:1228-1232`)
  - `core/app/app_manager.py:1004-1017, 953-976` — `refresh_interfaces` / `refresh_interface` have no per-tab exception guard
  - `sim_agent_service/simulator.py:233-260` — `_handle_open` accepts `__context_window__` with model-supplied `params` (strips only reserved keys)
  - `core/agent/runner.py:832-860` — `_do_open_app` does the same for the production path
  - Contrast: open `issues/205-context-window-zero-cap-runner-simulator-drift.md` — covers only `0` vs `4096` cap resolution, not type coercion

## Problem

`ContextWindowHandler.generate_interface` does arithmetic directly on whatever
is stored in the tab's params:

```python
# core/context_window/handler.py:14-19
used_tokens = params.get("used_tokens", 0)
max_tokens = params.get("max_tokens", 4096)
if max_tokens > 0:
    pct = (used_tokens / max_tokens) * 100   # TypeError on a str/None/max_tokens="..."
```

Both dispatch paths let a model open a `__`-prefixed system tab with arbitrary
params (the runner at `:832-860`, the simulator at `:233-260` — neither rejects
`__context_window__`, and `strip_reserved_action_keys` removes only harness keys
and underscore-prefixed names). Once a bad value is stored, the very next
context rebuild renders that tab **before** the manager overwrites the params
with integers:

```python
# core/app/app_manager.py:1125-1126
records = self.list_open_apps(agent_id)
self.refresh_interfaces(agent_id, records=records)   # renders the poisoned tab
```

`refresh_interface`/`refresh_interfaces` (`:953-1017`) have no exception guard,
so `get_agent_context` raises `TypeError: unsupported operand type(s) for /:
'str' and 'int'` and the turn aborts. Setting `used_tokens="abc"` (or `None`, or
a non-numeric `max_tokens`) on `__context_window__` therefore kills both the
production agent turn and the human's rehearsal loop, and persists until the
tab is closed or an admin path repairs the DB. This is distinct from #205, which
is about the *value* `0` being resolved differently on the two paths, not about
type coercion of stored params.

## Why it matters (vision link)

`VISION.md:22-23` — every app must be human-drivable through the simulator and a
human must always be able to step into the agent's shoes; one malformed open
command ends the rehearsal before the human can observe anything. `agent.md`
testing rule #3 makes the simulator the contract, and this is a shared-core
crash that hits runner and simulator alike. A single model-supplied string
turns a routine observation tab into a persistent denial of service for that
agent.

## Suggested fix

Core/harness fix is required — `__context_window__` is a built-in system tab
whose renderer is core-owned, not an installable app. One session:

1. In `core/context_window/handler.py:14-19`, coerce both params defensively
   before arithmetic: parse to `float` with a safe default (`0` for
   `used_tokens`, `4096` for `max_tokens`), reject `NaN`/`Infinity`, clamp
   `max_tokens` to `>= 0`, and guard the division. Keep the existing
   `Tokens: X / Y` and `Usage: N% full` render shape for valid values.
2. Optionally reject or normalize non-numeric params at the `open_app` funnel
   as defense in depth, but the renderer must be self-contained because params
   can also arrive from persisted state and `_update_tabs`.
3. Verify by observation in `python -m cli_service.server -s`: open
   `__context_window__` with `{"used_tokens": "abc"}` (and separately
   `{"max_tokens": null}`), then submit a `context` command and read the full
   rebuilt context — it must render a bounded, numeric usage line with no
   exception; repeat with valid values and confirm the output is unchanged from
   today.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.
