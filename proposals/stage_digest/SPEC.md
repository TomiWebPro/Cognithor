# Proposal: `stage_digest` (media)

Status: accepted by gate (2026-11-17) — built by dept/media and merged to main by gate (2026-11-17); live in `apps/stage_digest/`. See `proposals/README.md`.

## Purpose (the weakness)
The composition story is `workflow`: it fans a recipe out into staged tabs
(`search → read → edit → test` via `_open_tabs`) so a human can step through.
But composition stops at **fan-out** — there is no *collect* step. After the
agent opens five staged tabs, nothing summarizes what each stage produced; the
agent must reopen every tab to read its result, loses the cross-tab picture on
each context rebuild, and has no compact "here is the pipeline state" object to
hand off. The result is "many tabs, no overview", which is where composing
existing apps stalls.

`stage_digest` is a read-only **aggregator** that reads the agent's current
open tabs and renders one compact digest: per-tab `app_id / label / status /
result summary`, a present-vs-expected stage check (flags missing recipe
stages), and a handoff-ready JSON of key results. It is the observe/collect
step that pairs with `workflow`'s execution/fan-out layer — fully visible in
the simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "stage_digest",
    "name": "Stage Digest",
    "description": "Collect the agent's open tabs into one compact digest: per-stage status/results, missing-stage flags and a handoff-ready JSON summary.",
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧾",
    "parameters": [
        {"name": "agent_id", "type": "string", "description": "Agent whose open tabs are read (default current agent when supplied by the runner).", "required": False, "default": ""},
        {"name": "recipe", "type": "string", "description": "Expected stage set: search_read_edit_test|research|custom.", "required": False, "default": "search_read_edit_test", "enum": ["search_read_edit_test", "research", "custom"]},
        {"name": "expected", "type": "string", "description": "Comma-separated app_ids expected (used when recipe=custom).", "required": False, "default": ""},
        {"name": "tabs", "type": "list", "description": "Explicit [{app_id, tab_label, result?, error?}] fallback when live tabs are unavailable.", "required": False},
        {"name": "max_tabs", "type": "integer", "description": "Max tabs summarized (cap 30).", "required": False, "default": 15},
        {"name": "max_chars", "type": "integer", "description": "Digest character cap (cap 12000).", "required": False, "default": 6000},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a tab set was read and summarized.", "required": True},
        {"name": "tab_count", "type": "integer", "description": "Number of tabs summarized.", "required": False},
        {"name": "tabs", "type": "list", "description": "Capped [{app_id, tab_label, status, summary}] rows.", "required": False},
        {"name": "present", "type": "list", "description": "Expected app_ids that are open.", "required": False},
        {"name": "missing", "type": "list", "description": "Expected app_ids not open.", "required": False},
        {"name": "digest", "type": "string", "description": "Compact tab-readable digest text (capped).", "required": False},
        {"name": "handoff_json", "type": "string", "description": "Capped JSON of key tab results for handoff to the next step.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether tabs or digest were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error when no tab source is available.", "required": False},
    ],
}
```

## Handler plan (`handler.py`)
- Class `StageDigestHandler(AppHandler)`; imports only `AppHandler` + `apps._lib`
  (`interface`, `output`). No cross-app imports, no core edits.
- **Tab source (two paths):**
  1. Prefer the explicit `tabs` param (a list of dicts) — pure, offline, and the
     human-drivable path in the simulator.
  2. Else, if `agent_id` is present, reach the open-tab store through the
     injected context exactly as `memory_search` does:
     `mgr = getattr(self.ctx, "_agent_app_mgr", None)`;
     `list_open_apps = getattr(mgr, "list_open_apps", None)`;
     call `list_open_apps(agent_id)` and map each `AgentOpenAppRecord`
     (`app_id`, `tab_label`, `params` JSON → `result`/`last_result`/`error`,
     `interface_text`). If neither source is available → `success=False, error`
     with a hint to pass `tabs` or `agent_id`.
  - A supported helper is requested in `proposals/_lib-requests.md`
    (`apps/_lib/tabs.py` + `AppHandlerContext.list_open_tabs`) so this duck-typing
    can be removed once gate lands it; behaviour must stay identical.
- **Derive status** per tab from its stored result: `ok` (result.success true),
  `error` (result.error or success false), or `open` (no result yet). Build a
  short `summary` from a compact allowlist of keys (`success`, `status`,
  `error`, `match_count`, `returned_count`, `path`, `line_count`, `tab_id`,
  `past_action_summary`) via `output.truncate_text(max_chars=160)` — never the
  bulky `body`/`content`/`matches` fields.
- **Expected set:** map `recipe` to a default stage list
  (`search_read_edit_test` → `file_search,read_from_file,edit_file,terminal`;
  `research` → `web_search,fetch_url,html_to_text,source_notebook`);
  `custom` uses comma-separated `expected`. Compute `present`/`missing` by
  app_id membership (deduped).
- **execute(params):** clamp caps; read tabs; cap at `max_tabs` (set
  `truncated`); build rows, `digest` (header, counts, numbered rows, `Missing:
  ...` line) and `handoff_json` (capped JSON of `{app_id, tab_label,
  key_result}`). Add `past_action_summary`. Apply the standard `_update_tabs`
  self-tab rewrite when `_tab_label` is present.
- **generate_interface:** `interface.build_interface` — header `[stage_digest]
  (label)`, `Tabs: N`, `Present/Missing`, the `digest` preview via
  `output.truncate_lines`, then `Handoff: <handoff_json>`. Empty hint:
  `execute with {"agent_id": "..."} or {"tabs": [...]}`.
- **get_action_summary:** `stage_digest: N tabs, missing=<csv>`.
- **Safety:** read-only (never writes tabs/files), no shell/network/secrets;
  caps on tabs/digest/json and allowlisted summary fields only.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → agent menu → install/enable `stage_digest`.
2. Run a `workflow` fan-out first so several staged tabs are open (or seed
   `tabs` explicitly) → then `{"open_app": "stage_digest"}` → READ header +
   "Not executed yet" hint.
3. `{"command": "execute", "app_id": "stage_digest", "action": {"agent_id": "<id>", "recipe": "search_read_edit_test"}}`
   → READ `Tabs: 4`, per-tab rows with `status`/`summary`, `Missing:` line.
4. With only 3 stages open → observe the fourth app_id in `missing`.
5. Execute with explicit `{"tabs": [{"app_id": "fetch_url", "tab_label": "src", "result": {"success": true, "status": 200}}], "recipe": "research"}`
   → READ the offline path digest + handoff JSON; observe clean `ok` status.
6. Execute with neither `agent_id` nor `tabs` → READ clean `success=False`
   hint; execute with tiny `max_tabs`/`max_chars` → observe `truncated=true`.
7. `{"list_tabs": true}` → confirm `_update_tabs` kept a single digest tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is the collect/observe counterpart to media's `workflow`
composite app, completing the compose-then-observe loop without any new core
dependency. Queue rank: **immediately after `workflow`** — `workflow` creates
the staged tabs, `stage_digest` is the natural next step that reads them back
into one human-observable view.
