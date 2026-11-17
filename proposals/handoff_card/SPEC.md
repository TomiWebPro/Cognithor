# Proposal: `handoff_card` (media)

Status: accepted by gate (2026-11-17) — built by dept/media and merged to main by gate (2026-11-17); live in `apps/handoff_card/`. See `proposals/README.md`.

## Purpose (the weakness)
The composition stack is now rich: mem's `task_board` plans, media's
`recipe_book` saves reusable step lists and `workflow` fans them out into staged
tabs, `stage_digest` collects those tabs into a digest, and `data_join` merges
named row-sets. But there is still no **data-passing layer** between composed
steps: no way to take a named result field from one tab and bind it as an input
parameter of the next app, without the agent hand-copying values out of bulky
interfaces on every turn. Concretely, agents:

1. **Hand-copy values** — after `web_search` returns a URL, the agent must read
   the raw tab, find the URL, and retype it into `fetch_url`'s params. Across a
   5-step recipe this is repeated context reconstruction every turn.
2. **Lose intermediate results** — `stage_digest` only *summarizes* tabs with an
   allowlisted set of keys; it is observation, not reusable structured state.
   There is no named variable store that later steps can address.
3. **Re-compose from scratch** — `data_join` handles tabular row-sets only;
   scalar results (a URL, a path, a count, a claim) have no stable name to pass
   forward, so `recipe_book` recipes stay parameterless skeletons.

`handoff_card` is a per-agent, tab-state **variable store** of named cards:
`capture` a card from an explicit `value` (offline/human path) or from a live
tab's allowlisted result fields (via the accepted `_lib/tabs.py` helper when it
lands, with the `stage_digest` duck-typed fallback today), then `bind` a card
into a ready-to-paste params sketch for a target `app_id` via a `param_map`. It
is the glue that makes `workflow` recipes data-driven rather than copy-paste,
distinct from `stage_digest` (human digest) and `data_join` (row-set joins).
Read-only on other tabs, bounded, fully human-observable in the simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "handoff_card",
    "name": "Handoff Card",
    "description": (
        "Per-agent tab-state variable store for composing apps: capture named "
        "cards from explicit values or open-tab result fields, list/get them, "
        "and bind a card into ready-to-paste params for a target app."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔗",
    "parameters": [
        {"name": "op", "type": "string", "description": "capture|list|get|bind|remove|clear (default list).", "required": False, "default": "list", "enum": ["capture", "list", "get", "bind", "remove", "clear"]},
        {"name": "name", "type": "string", "description": "Card name for capture/get/bind/remove.", "required": False},
        {"name": "value", "type": "object", "description": "Explicit {field: value} to capture (offline/human path; wins over live tabs).", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent whose open tabs are read for capture (live path).", "required": False},
        {"name": "tab_label", "type": "string", "description": "Open tab label to capture from (live path).", "required": False},
        {"name": "keys", "type": "string", "description": "Comma-separated allowlisted result fields to capture from a tab.", "required": False, "default": "success,status,error,path,url,match_count,tab_id"},
        {"name": "app_id", "type": "string", "description": "Target app id for op=bind.", "required": False},
        {"name": "param_map", "type": "object", "description": "For bind: {targetParam: cardField} mapping.", "required": False},
        {"name": "max_cards", "type": "integer", "description": "Card cap (max 20).", "required": False, "default": 10},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "cards", "type": "list", "description": "Capped [{name, fields}] rows.", "required": True},
        {"name": "card_count", "type": "integer", "description": "Number of cards.", "required": True},
        {"name": "card", "type": "object", "description": "Selected card for op=get.", "required": False},
        {"name": "binding", "type": "string", "description": "Capped JSON {param: value} ready to paste as the target app's execute params (op=bind).", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op, missing name/source or unknown card/field.", "required": False},
    ],
    "config_schema": [
        {"name": "max_cards", "type": "integer", "label": "Max Cards", "description": "Maximum cards kept (1-20).", "required": False, "default": 10},
        {"name": "max_chars", "type": "integer", "label": "Max Field Chars", "description": "Per field-value char cap (max 1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `HandoffCardHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits.
- **State:** `cards` (dict `{name: {field: value}}`) is read from `params`;
  after each mutating op the handler returns `_update_tabs` that rewrites this
  app's own tab params with the new cards under the same `_tab_label` (the
  `task_board`/`source_notebook` pattern), so variables survive the per-turn
  context rebuild. Per-agent, per-tab — no shared mutable state.
- **capture:**
  - Explicit `value` dict wins (offline/human path): filter to the `keys`
    allowlist and store each value via `output.truncate_text(max_chars)`.
  - Else live path: read the agent's open tab via the accepted
    `apps/_lib/tabs.py::list_open_tabs(agent_id)` helper when available; until
    gate lands it, fall back to the `stage_digest` route
    (`ctx._agent_app_mgr.list_open_apps(agent_id)`, else a read-only
    `agent_open_apps` query through `ctx._agent_app_mgr._svc`). Find the tab by
    `tab_label` (or `app_id`), then pull only the allowlisted result keys —
    never bulky `body`/`content`/`matches` fields. No source or no matching tab
    → clean `success=False` error.
  - Cap cards at `max_cards`; reject an empty `name`.
- **list / get:** no mutation; `get` returns the named card, unknown name →
  clean error.
- **bind:** require `name`, `app_id` and `param_map`; for each
  `{targetParam: cardField}` take `card[cardField]`, build a JSON sketch
  `{param: value}` with `json.dumps` and `output.truncate_text`; a missing card
  field is reported as a clean error (no silent empty param). Emits `binding`
  ready to paste as the target app's `execute` `action`.
- **remove / clear:** delete one named card / all cards.
- **generate_interface:** `interface.build_interface` — header
  `[handoff_card] (label)`, `Cards: N`, numbered `name: {k: v, ...}` rows and a
  `Binding: <json>` line via `output.truncate_lines` (cap ~20 lines). Empty
  hint: `execute with {"op": "capture", "name": "src1", "value": {...}}`.
- **get_action_summary:** `handoff_card: <op> -> cards=N [bind=<app_id>]`.
- **Safety:** deterministic, tab-state only; the live path is read-only and
  touches no other tab; no writes to files, no shell, no network, no secrets;
  bounded cards/fields/chars; allowlisted fields only. The live path relies on
  the already-accepted `_lib/tabs.py` request in `proposals/_lib-requests.md`
  (gate owns `_lib/`); no *new* shared helper is requested.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `handoff_card`.
2. `{"open_app": "handoff_card", "params": {}}` → READ header + `Cards: 0` +
   "Not executed yet" hint.
3. `{"command": "execute", "app_id": "handoff_card", "action": {"op": "capture", "name": "src1", "value": {"url": "https://example.com/a", "status": 200, "title": "A"}}}`
   → READ one card `src1` with the three fields.
4. Capture a second card, then `{"op": "list"}` → READ `Cards: 2` and both
   rows.
5. `{"op": "bind", "name": "src1", "app_id": "source_notebook", "param_map": {"url": "url", "claim": "title"}}`
   → READ a `binding` JSON `{"url": "...", "claim": "A"}` ready to paste as
   `source_notebook` execute params; observe it is capped.
6. `{"op": "get", "name": "src1"}` → READ the card; `{"op": "get", "name":
   "nope"}` and a bind with a missing field → READ clean `success=False`
   errors, cards unchanged.
7. Live path: run a `web_search` first (open tab), then `{"op": "capture",
   "name": "hit", "agent_id": "<id>", "tab_label": "<label>", "keys": "success,status"}`
   → READ only the allowlisted fields captured (offline `value` path remains
   the fallback when live tabs are unavailable).
8. `{"op": "remove", "name": "src2"}` → READ one card; `{"op": "clear"}` →
   READ empty.
9. `{"list_tabs": true}` → confirm `_update_tabs` kept a single card tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is composition glue beside media's `workflow`, `recipe_book`,
`stage_digest` and `data_join` — a named, reusable variable store so recipes
can pass real values between steps instead of hand-copying. Queue rank: **first
in the media queue** — media is fully built/idle; this closes the one remaining
gap in the compose loop (structured hand-off between steps), and it pairs with
mem's `task_board` and media's `recipe_book`/`workflow` without any core or new
shared-helper dependency.
