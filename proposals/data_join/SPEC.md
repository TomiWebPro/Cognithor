# Proposal: `data_join` (media)

Status: accepted by gate (2026-11-17) — built by dept/media and merged to main by gate (2026-11-17); live in `apps/data_join/`. See `proposals/README.md`.

## Purpose (the weakness)
Composing existing apps means chaining tab outputs: `workflow` fans out stages
into tabs, `stage_digest` collects their status/results, and `task_board`
tracks progress. But there is no way to **combine the data** those stages
produced. When an agent runs `csv_table` to get one table and `sqlite_query`
(or another `csv_table`) to get another, the only way to correlate them is to
read both tabs, copy the rows into its own context, and join them mentally —
expensive, error-prone, and it burns context on every turn.

`data_join` is a tiny, deterministic **relational join over tab outputs** held
in tab state. It ingests named row-sets (each a list of `{column: value}` dicts,
the shape `csv_table`/`sqlite_query` already emit) and combines them on a key:
`inner`/`left`/`right` join, plus `union`/`intersect`/`dedupe` for set-style
composition. It renders the joined rows compactly in a tab so a human can step
through it in the simulator, and reports capped output + truncation.

It is deliberately distinct from its siblings: `workflow` = fan-out tabs,
`stage_digest` = summarize tabs, `task_board` = plan steps, `data_join` =
**merge** the data across tabs. It needs no new shared helper, no network and
no filesystem I/O — the agent supplies the row-sets explicitly (or names them
for a live-tab read via the injected context, with an offline `inputs` path
for the simulator). Extension-only, human-observable, bounded.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "data_join",
    "name": "Data Join",
    "description": (
        "Compose app outputs: join/union/intersect/dedupe named row-sets held "
        "in tab state (the {column:value} rows csv_table/sqlite_query emit). "
        "Bounded, read-only, human-observable in the simulator."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧩",
    "parameters": [
        {"name": "op", "type": "string", "description": "load|join|union|intersect|dedupe|list|clear (default list).", "required": False, "default": "list", "enum": ["load", "join", "union", "intersect", "dedupe", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Row-set name for op=load.", "required": False},
        {"name": "rows", "type": "list", "description": "List of {column:value} rows for op=load.", "required": False},
        {"name": "left", "type": "string", "description": "Name of the left row-set.", "required": False},
        {"name": "right", "type": "string", "description": "Name of the right row-set.", "required": False},
        {"name": "on", "type": "string", "description": "Column name to join on (present in both sets).", "required": False, "default": "id"},
        {"name": "how", "type": "string", "description": "inner|left|right (default inner) for op=join; dedupe key for op=dedupe.", "required": False, "default": "inner", "enum": ["inner", "left", "right"]},
        {"name": "max_rows", "type": "integer", "description": "Max output rows (cap 200).", "required": False, "default": 50},
        {"name": "max_chars", "type": "integer", "description": "Max characters in the rendered preview (cap 8000).", "required": False, "default": 4000},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "sets", "type": "list", "description": "Capped [{name, rows}] row-set summaries currently held.", "required": False},
        {"name": "columns", "type": "list", "description": "Output column names.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped joined/output rows.", "required": False},
        {"name": "row_count", "type": "integer", "description": "Output rows before the return cap.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether rows or chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on missing set, absent join key, or invalid op.", "required": False},
    ],
    "config_schema": [
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum output rows kept (1-200).", "required": False, "default": 50},
        {"name": "max_sets", "type": "integer", "label": "Max Sets", "description": "Maximum named row-sets held (1-20).", "required": False, "default": 8},
    ],
}
```

## Handler plan (`handler.py`)
- Class `DataJoinHandler(AppHandler)`; imports only `AppHandler` and
  `apps._lib.*` (`interface`, `output`). No cross-app imports, no core edits.
- **State:** `sets` = `{name: [ {column: value}, ... ]}` read from `params`;
  `last_result` = `{columns, rows}`. After each op, return `_update_tabs`
  rewriting this app's own tab params with the new state under the same
  `_tab_label`, so it survives the per-turn context rebuild. Per-agent,
  per-tab — no shared mutable state. Cap `max_sets`, `max_rows`, row width.
- **Live-tab input (optional):** if `ctx.list_open_tabs(agent_id)` (the
  accepted `apps/_lib/tabs.py` helper, not yet landed) is available, `load`
  may accept a tab reference and read its stored result rows; otherwise the
  explicit `rows` offline path is used. Never duck-type core internals;
  degrade gracefully to `rows` when the helper is absent.
- **execute(params):** apply `op`:
  - `load` → validate `rows` is a list of flat dicts; store under `name`
    (cap rows/row width),
  - `join` → hash-join `left`/`right` on column `on`; `inner`/`left`/`right`
    semantics; on key collision suffix right columns `_right`; missing set or
    absent `on` column → `success=False, error`,
  - `union`/`intersect`/`dedupe` → set-style composition over row tuples,
  - `list` → no mutation; `clear` → empty state.
  Result rows capped at `max_rows` with pre-cap `row_count` and `truncated`.
- **generate_interface:** `interface.build_interface` — header
  `[data_join] (label)`, named-sets summary, `columns`, `N rows` (+`truncated`),
  then a compact aligned preview via `output.truncate_lines`/`truncate_text`
  (cap `max_chars`, ~30 lines). Empty hint:
  `execute with {"op": "load", "name": "a", "rows": [...]}`.
- **get_action_summary:** `data_join: <op> <left>+<right> -> N rows`.
- **Safety:** deterministic, in-memory-only (tab state), no network/filesystem,
  no code execution, no secrets; bounded sets/rows/columns/chars.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `data_join`.
2. `{"open_app": "data_join", "params": {}}` → READ context: header + empty
   "Not executed yet" hint.
3. `{"command": "execute", "app_id": "data_join", "action": {"op": "load", "name": "users", "rows": [{"id": 1, "name": "ann"}, {"id": 2, "name": "bob"}]}}`
   and a second load `{"name": "scores", "rows": [{"id": 1, "score": 9}]}` →
   READ: two named sets listed with row counts.
4. `{"op": "join", "left": "users", "right": "scores", "on": "id", "how": "left"}`
   → READ: joined rows, `columns`, `row_count`, left row with no score shown
   empty.
5. `{"op": "join", ..., "how": "inner"}` → READ: only the matched row;
   `{"op": "union", "left": "users", "right": "scores"}` → READ deduped set
   summary.
6. `{"op": "join", "left": "missing", ...}` → READ clean `success=False`
   error; `{"op": "join" ... "on": "nope"}` → READ absent-key error; state
   unchanged.
7. `{"op": "clear"}` → READ empty; `{"list_tabs": true}` → confirm
   `_update_tabs` kept a single tab; `{"close_tab": "<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is a composite/data app in the family of `workflow` (fan-out)
and `stage_digest` (collect) — the merge step that completes the compose loop
— and is stdlib-only with no new shared dependency (it uses the already-
accepted `_lib/tabs.py` helper when available, with an offline fallback).
Queue rank: **first in the media queue** — the media queue is fully built/idle,
and composing chained app outputs into usable data is the remaining gap in the
"compose existing apps" story.
