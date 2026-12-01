# [P1] Frozen core gains a dead, app-specific `agent_mgr` handle for a nonexistent `creator_mode` app

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `core/app/app_manager.py:220-226` — `AppHandlerContext.__init__` gains `agent_mgr: Optional[object] = None`, the comment "World-control handle for the creator_mode app only (see world_* delegates below). None in unit contexts without a full stack.", and `self._agent_mgr = agent_mgr`. This hunk is currently an uncommitted working-tree edit on `main`.
  - `core/app/app_manager.py:496-498` — the only production construction of `AppHandlerContext` (in `scan_app_handlers`) passes only `agent_app_mgr` and `app_tab_mgr`; it never supplies `agent_mgr`.
  - `sim_agent_service/simulator.py:150-152` and `api_service/main.py:76-82` — both dispatch setups reach handlers only through `scan_app_handlers`, so neither path can pass the new handle.
  - `core/app/app_manager.py:233-282` — the sanctioned surface already exists: `agent_app_mgr: Optional[AgentAppManager]` carries the real manager, plus `get_app_config()`, `list_open_tabs()` and `app_store()` delegates. The new untyped `object` handle overlaps all of these.
  - `VISION.md:12-15,35-36`, `agent.md:25`, `COORDINATION.md:5-6,19,23-24` — extension-only rule and frozen-core boundary.

## Problem

A core edit in the frozen layer adds a second "agent manager" handle to every
app handler context, named after a single app and typed as `object`:

```python
# core/app/app_manager.py:218-226  (current working tree)
class AppHandlerContext:
    def __init__(self, agent_app_mgr: Optional[AgentAppManager] = None,
                 app_tab_mgr: Optional["AppTabManager"] = None,
                 agent_mgr: Optional[object] = None):
        self._agent_app_mgr = agent_app_mgr
        # World-control handle for the creator_mode app only (see world_*
        # delegates below). None in unit contexts without a full stack.
        self._agent_mgr = agent_mgr
```

Three concrete defects:

1. **Vision break / frozen-core edit.** `VISION.md:12-15` says new capability
   is `apps/<id>/manifest.py + handler.py` with zero core edits, and that a
   capability needing core means the app design is wrong. Here the shared core
   class is modified to serve one app's domain ("world control"). No other
   change in the tree accompanies it, and no gate approval is recorded
   (`COORDINATION.md:19,24` makes the gate the sole editor of shared layers).
2. **Dead on arrival.** `grep -rn 'AppHandlerContext('` finds only
   `core/app/app_manager.py:496-498` as a production caller, and it does not
   pass `agent_mgr`. Both the simulator and the API build handlers via
   `scan_app_handlers`, so `ctx._agent_mgr` is always `None` in both dispatch
   paths. A human driving `python -m cli_service.server -s` can never exercise
   whatever the handle was meant to enable.
3. **Dangling, misleading contract.** The comment promises "world_* delegates
   below", but there are no `world_*` methods anywhere in the file (the only
   other `world` mentions are this comment and an unrelated one near `:968`).
   `creator_mode` does not exist under `apps/`, `proposals/`, `queues/` or any
   build worktree, and `Optional[object]` gives handlers no typed contract.

Verified not-duplicate: `grep -ril 'creator_mode\|world.control' issues/` returns
zero hits; `grep -ril 'agent_mgr' issues/` returns only runtime/parity issues
(#170, #214, #280, #329, #335, #363, #464, #480 …) about manager services and
saved-context parity, none about this constructor parameter or an app-specific
world-control handle.

## Why it matters (vision link)

`VISION.md:12-15` — "Growth is extension-only … `core/` … [is] frozen — if a
capability seems to need a core change, the app design is wrong." The edit
violates this directly and is the only core-layer change in the working tree.
`VISION.md:35-36` and `agent.md:20-23` require the agent world to be tabs and
human-observable via the simulator; an unreachable `None` handle in every app
context is invisible state that cannot be stepped through or demonstrated.
`COORDINATION.md:5-6,23` forbids app edits to `core/`; the shared handle would
also have to be built twice if a second app wanted it, which is exactly the
leverage failure `VISION.md:34` calls out.

## Suggested fix

1. Revert the whole hunk at `core/app/app_manager.py:220-226`: drop the
   `agent_mgr` parameter, its comment and `self._agent_mgr`. No replacement is
   needed — `agent_app_mgr` plus `get_app_config()` / `list_open_tabs()` /
   `app_store()` already cover sanctioned app access.
2. If "world control" is a real capability, implement it as
   `apps/<id>/manifest.py + handler.py` using those existing accessors and
   tab-authoritative state, so the simulator renders it. Do not add a second
   untyped core handle. If gate-approved core authority is genuinely required,
   get explicit gate sign-off per `COORDINATION.md:19,24` before touching core;
   do not do it unilaterally in an app run.
3. Verify by observation, not assertion: after the revert, confirm
   `grep -n '_agent_mgr\|creator_mode' core/app/app_manager.py` has no hits, and
   drive one existing app in `python -m cli_service.server -s` to confirm its
   tabs and `__past_actions__` are unchanged.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.
