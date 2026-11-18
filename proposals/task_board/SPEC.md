# Proposal: `task_board` (mem)

Status: accepted by gate (2026-11-17) — built by dept/mem (commit 395a277) and merged to main by gate (2026-11-18, merge cdf1a0f); live in `apps/task_board/`, checked off in `BATCH-QUEUE.md` and listed in README (120 apps). mem-check #7065 PASS verified manifest/handler + open→execute→READ context; gate's post-merge `python3 tests/sim_observe.py` (exit 0, all manifests OK, 120-app catalog incl. task_board; open=opened adds=[1, 2, 3] done=1/3 next='read three results' remove_total=2, bad index 99 clean success=False "index 99 out of range (1-2)", after_bad_total=2, clear_total=0 board_tabs=1) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)
For **composing existing apps** (and any multi-step loop), the agent loses the
plan across turns: past-actions is a rolling *log*, and notes/diary are prose —
neither is a checklist with progress. The media-dept `workflow` app can fan out
tabs for a recipe, but there is no lightweight, always-visible place that says
"here are the steps, 2 of 5 done, next is X". Without it, agents loop, skip
steps, or forget what they were composing.

`task_board` is a tiny per-agent checklist held **entirely in tab state**: add a
step, mark done, remove, clear. Because state lives in `_update_tabs` params,
it needs no filesystem/DB and is fully human-observable in the simulator — the
agent (or a human stepping in) can always read the plan and its progress. It is
the planning layer that complements `workflow`'s execution layer.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "task_board",
    "name": "Task Board",
    "description": "Per-agent checklist held in tab state: add/done/remove/clear steps with a live progress view.",
    "version": "1.0.0",
    "author": "ideate",
    "icon": "✅",
    "parameters": [
        {"name": "op", "type": "string", "description": "show|add|done|remove|clear (default show).", "required": False, "default": "show", "enum": ["show", "add", "done", "remove", "clear"]},
        {"name": "task", "type": "string", "description": "Step text for op=add.", "required": False},
        {"name": "index", "type": "integer", "description": "1-based step for op=done/remove.", "required": False},
        {"name": "tasks", "type": "list", "description": "Seed [{text, done}] list when opening/init.", "required": False},
        {"name": "title", "type": "string", "description": "Board title.", "required": False, "default": "Plan"},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "tasks", "type": "list", "description": "Current [{text, done}] steps.", "required": True},
        {"name": "total", "type": "integer", "description": "Number of steps.", "required": True},
        {"name": "done_count", "type": "integer", "description": "Steps marked done.", "required": True},
        {"name": "next_text", "type": "string", "description": "Text of the first undone step.", "required": False},
        {"name": "error", "type": "string", "description": "Error on an invalid op/index.", "required": False},
    ],
}
```

## Handler plan (`handler.py`)
- Class `TaskBoardHandler(AppHandler)`; imports only `AppHandler` + `apps._lib`
  (`interface`, `output`). No cross-app imports, no core edits, no I/O.
- **State:** `tasks` (list of `{"text": str, "done": bool}`) and `title` are
  read from `params`; after each op the handler returns `_update_tabs` that
  rewrites this app's own tab params with the new `tasks`/`title` under the same
  `_tab_label`, so state survives the per-turn context rebuild. Per-agent,
  per-tab — no shared mutable state.
- **execute(params):** load/seed tasks; apply `op`:
  - `add` → append `{"text": task, "done": False}` (reject empty text),
  - `done`/`remove` → apply to 1-based `index` (out-of-range → `success=False`,
    `error`),
  - `clear` → empty list,
  - `show` → no mutation.
  Compute `total`, `done_count`, `next_text`; return result plus `_update_tabs`.
  Cap board size (e.g. 50 steps) and step text length (e.g. 200 chars).
- **generate_interface:** `interface.build_interface` — header `[task_board] (label)`,
  a `Progress: done/total` line, numbered `[x]`/`[ ]` steps via
  `output.truncate_lines` (cap ~20 shown), and a `Next: ...` line. Empty hint:
  `execute with {"op": "add", "task": "..."}`.
- **get_action_summary:** `task_board: <op> -> done/total, next=<next_text>`.
- **Safety:** deterministic, in-memory-only (tab state), no secrets, no network,
  no filesystem, bounded size.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → agent menu → install/enable `task_board`.
2. `{"open_app": "task_board", "params": {"title": "Research", "tasks": []}}`
   → READ context: `Progress: 0/0`, `Next: (none)`.
3. `{"command": "execute", "app_id": "task_board", "action": {"op": "add", "task": "web_search topic"}}`
   → READ: step 1 `[ ] web_search topic`, `Next: web_search topic`.
4. Add two more steps, then `{"op": "done", "index": 1}` → READ:
   `Progress: 1/3`, step 1 `[x]`, `Next: <second step>`.
5. `{"op": "remove", "index": 2}` → READ two steps; `{"op": "clear"}` → READ empty board.
6. `{"op": "done", "index": 99}` → READ clean `success=False` error, board unchanged.
7. `{"list_tabs": true}` → confirm `_update_tabs` kept a single board tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **mem**
Rationale: a small working-memory/automation app — per-agent persistent state,
sibling to `memory_search`/`reminder` — and the planning layer that pairs with
media's `workflow` composite app. Queue rank: **first in the mem queue** — it is
cheap, dependency-free, and makes every other loop (research, coding, workflow)
explicit and observable.
