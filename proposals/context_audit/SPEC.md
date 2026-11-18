# Proposal: `context_audit` (media)

Status: accepted by gate (2026-11-17) — built by dept/media (commit 41cde9d) and merged to main by gate (2026-11-18, merge e3457f2); live in `apps/context_audit/`, checked off in `BATCH-QUEUE.md` and listed in README (102 apps). media-check #6891 PASS verified manifest/handler + open→execute→READ context with no simulator drift; gate's post-merge `tests/sim_observe.py` ran clean (exit 0, all manifests OK, 102-app catalog incl. context_audit) as final proof. See `proposals/README.md`.

## Purpose (the weakness)
Cognithor rebuilds the agent's whole world from `generate_interface()` every
turn, so **every wasted token in an open tab is paid on EVERY turn**
(VISION.md, "Lean and fast", auditor lens #3 — waste). Composed runs make this
acute: `workflow` fans out staged tabs, `loop_control` retries open more, and
`stage_digest` collects them, but nothing ever prunes. Concretely, agents:

1. **Carry stale and empty tabs forever.** A "Not executed yet" tab from an
   abandoned plan, a consumed staged tab, or an oversized dump stays open for
   the rest of the run, re-rendered each turn. No app reports which tabs are
   stale, duplicated or oversized.
2. **Have no reclaim signal.** `stage_digest` summarizes *what happened* in the
   tabs (status/results/missing-stage flags) but never says *what to drop*; an
   agent cannot answer "how much context can I reclaim?" without manually
   counting tab characters.
3. **Cannot see hygiene in the simulator.** A human stepping into a long run
   sees a wall of tabs with no compact size/staleness/duplicate view and no
   ready-to-paste close list — the human-drivability rule in VISION.md is
   weakened exactly where context bloat hurts most.

`context_audit` is a read-only, deterministic **tab-hygiene auditor**: accept a
capped explicit `tabs_json` descriptor list (offline path) or an optional
allowlisted live-tab read via the already-requested `apps/_lib/tabs.py` helper
with offline fallback; classify each tab `{id, label, app, chars, staleness,
flags, reason}`; compute `total_chars`, `reclaimable_chars` and stale/duplicate/
oversized counts; and emit a capped `close_list` ordered by reclaimable size
plus a ready-to-paste `close_tab` hint sequence. It **never mutates another
tab** — the agent or human decides what to close. Stdlib `json`/`re`, tab-state,
fully human-observable in the simulator. Distinct from `stage_digest` (content
digest) and `run_budget` (resource accounting): this is context *hygiene* over
the tab set itself.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "context_audit",
    "name": "Context Audit",
    "description": (
        "Read-only tab-hygiene auditor: from an explicit capped tabs_json (or "
        "optional allowlisted live-tab read with offline fallback), classify each "
        "tab by staleness/size/duplicate/empty flags, estimate reclaimable chars, "
        "and emit a capped close_list plus a ready-to-paste close_tab hint. No "
        "tab mutation outside this app, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧹",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "clear"]},
        {"name": "tabs_json", "type": "string", "description": "JSON array of tab descriptors: {id, label, app_id?, chars?, updated_turn?, executed?, staged?}. Primary offline path.", "required": False},
        {"name": "current_turn", "type": "integer", "description": "Agent turn number used for staleness math (default 0 = derive from max updated_turn).", "required": False, "default": 0},
        {"name": "stale_turns", "type": "integer", "description": "A tab not updated for this many turns is stale (1-100, default 3).", "required": False, "default": 3},
        {"name": "oversized_chars", "type": "integer", "description": "Tabs above this char count are oversized (100-20000, default 8000).", "required": False, "default": 8000},
        {"name": "include_fresh", "type": "boolean", "description": "Include fresh tabs in close_list when oversized/duplicate (default false).", "required": False, "default": False},
        {"name": "max_tabs", "type": "integer", "description": "Max tab descriptors consumed (1-100).", "required": False, "default": 60},
        {"name": "max_close", "type": "integer", "description": "Max close_list ids emitted (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per reason/label char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when an audit completed (a dirty result is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "tab_count", "type": "integer", "description": "Number of tab descriptors audited.", "required": False},
        {"name": "total_chars", "type": "integer", "description": "Sum of reported tab char counts.", "required": False},
        {"name": "reclaimable_chars", "type": "integer", "description": "Estimated chars reclaimed by closing close_list tabs.", "required": False},
        {"name": "stale_count", "type": "integer", "description": "Tabs classified stale.", "required": False},
        {"name": "duplicate_count", "type": "integer", "description": "Tabs flagged as duplicates of an earlier tab.", "required": False},
        {"name": "oversized_count", "type": "integer", "description": "Tabs flagged oversized.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{id, label, app, chars, staleness, flags, reason}] rows.", "required": False},
        {"name": "close_list", "type": "list", "description": "Capped tab ids to close, ordered by reclaimable chars desc.", "required": False},
        {"name": "close_hint", "type": "string", "description": "Ready-to-paste close_tab command sequence for close_list ids.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when tabs/rows/close/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed tabs_json, bad thresholds or missing tab id.", "required": False},
    ],
    "config_schema": [
        {"name": "stale_turns", "type": "integer", "label": "Stale Turns", "description": "Turns without update before a tab is stale (1-100).", "required": False, "default": 3},
        {"name": "oversized_chars", "type": "integer", "label": "Oversized Chars", "description": "Char count above which a tab is oversized (100-20000).", "required": False, "default": 8000},
        {"name": "max_close", "type": "integer", "label": "Max Close", "description": "Maximum close_list ids emitted (1-50).", "required": False, "default": 20},
    ],
}
```

## Handler plan (`handler.py`)
- Class `ContextAuditHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`;
  optional read-only `tabs` via the already-requested `apps/_lib/tabs.py`
  helper with offline fallback). No cross-app imports, no core edits, no tab
  mutation outside this app, no I/O.
- **Input:** prefer explicit `tabs_json` (a JSON array of descriptors); a
  non-list / oversized / missing-`id` item is a clean `success=False` error.
  Cap `max_tabs`. Optionally merge an allowlisted live-tab read (id/label/app/
  size/turn fields only) via the duck-typed `tabs` helper when present — the
  offline `tabs_json` path always works, so no new shared helper is required.
- **Classify** each descriptor, each with an inspectable `reason`:
  - `staleness` — `empty` when `executed=false` and no result/body was ever
    produced (the "Not executed yet" case), `stale` when
    `current_turn - updated_turn >= stale_turns`, else `fresh`.
  - `flags` — `not_executed` (explicit `executed=false`), `oversized`
    (`chars > oversized_chars`), `staged` (`staged=true`, a consumed `workflow`
    step), `duplicate` (same normalized `app_id+label` signature, or same
    `chars` + first 200 chars of body, as an earlier tab).
  - Close candidates = `empty` or `stale` or (duplicate/oversized and
    `include_fresh`); a current/fresh unique tab is never closed. Sort by
    `chars` desc, cap `max_close`, emit `close_list` and a ready-to-paste
    `close_tab` command sequence in `close_hint`.
  - `reclaimable_chars = sum(chars of close_list)`; `total_chars = sum(chars)`.
  - A dirty audit is `success=True` (a valid result, not an error).
- **State:** last audit summary echoed into this app's own tab via
  `_update_tabs` under the same `_tab_label` so a human can read it after the
  context rebuild (the `stage_digest`/`run_log` tab-authoritative pattern —
  no new #115 global). An explicit `audit_state` param wins so a human can
  seed/transplant state. Harness keys trusted/injected (#107); caps via
  `ctx.get_app_config` with an in-action fallback. `op=clear` resets the tab.
- **generate_interface:** `interface.build_interface` — header
  `[context_audit] (label)`, `Tabs: N  Chars: C  Reclaimable: R  Stale: S  Dups: D  Oversized: O`,
  capped `<id> <label> [stale|empty|fresh] <flags> — <reason> (chars)` rows and
  a `Close: <ids>` / `Next:` hint via `output.truncate_lines` (~50 lines).
  Empty hint: `execute with {"tabs_json": "[{\"id\":\"t1\",\"label\":\"Draft\",\"app_id\":\"answer_draft\",\"chars\":1200,\"updated_turn\":1}]", "current_turn": 6}`.
- **get_action_summary:** `context_audit: tabs=N chars=C reclaimable=R stale=S`.
- **Safety:** deterministic, read-only, stdlib only; no file/shell/network
  I/O, no writes, no secrets, no execution; bounded tabs/rows/close/chars.
  Never mutates a tab other than its own. No new shared helper (reuses
  `interface`/`output`, optional already-requested `tabs` helper with offline
  fallback).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `context_audit`.
2. `{"open_app": "context_audit", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `audit` with `tabs_json` containing one fresh unique tab (1200 chars,
   `updated_turn=6`, `executed=true`) and `current_turn=6` → READ
   `Stale: 0`, empty `close_list`, `reclaimable=0`.
4. Add a stale tab (`updated_turn=1`, 5000 chars, `executed=true`) → READ a
   `stale` row, it appears in `close_list`, `reclaimable` grows by 5000.
5. Add a "Not executed yet" tab (`executed=false`, 300 chars) → READ an
   `empty` + `not_executed` row and a `close_tab` hint for both ids.
6. Add two tabs with the same `app_id+label` signature → READ `duplicate`
   flags on the later one and `Duplicate: 1`.
7. Add an 9000-char tab with `oversized_chars=8000` → READ `oversized` flag;
   with `include_fresh=true` on a fresh oversized tab → READ it in
   `close_list`; with default `include_fresh=false` → READ it excluded.
8. `{"max_close": 1}` → READ `truncated=True` and a single-id `close_hint`;
   `{"tabs_json": "not json"}` and `{"tabs_json": "[{\"label\":\"x\"}]"}`
   (missing id) → READ clean `success=False` errors.
9. `{"op": "clear"}` → READ header reset; confirm via `list_tabs` that the
   audit app itself never closed another app's tab.
10. `{"list_tabs": true}` → confirm `_update_tabs` kept a single audit tab;
    `{"close_tab": "<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is the context-hygiene counterpart of the compose stack, beside
`stage_digest` (collect) and `run_budget` (govern) — tab-state, stdlib, no
I/O, no new shared helper, and it makes the VISION waste lens human-observable.
Queue rank: **fourth in the media queue**, behind the pending `run_log`
(first), `run_budget` (second) and `failure_recovery` (third): those apps make
a composed run observable and governable first; this audits the resulting tab
set so long runs stay cheap to render. Distinct from `stage_digest` — that
summarizes tab *contents*, this decides which tabs to drop.
