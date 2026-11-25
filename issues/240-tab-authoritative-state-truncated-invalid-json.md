# [P1] Tab-authoritative state is truncated into invalid JSON before echo, so the source-of-truth tab cannot round-trip

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths: apps/evidence_synth/handler.py:80-85,89-94,795-799,894-899; apps/research_loop/handler.py:26,838-851; apps/_lib/output.py:7-16

## Problem

These apps were converted to tab-authoritative state: `execute` reads state back from
the tab via `ctx.list_open_tabs()` and echoes the new state into `_update_tabs`. But the
echo serializes the whole canonical state to a JSON *string* and hard-truncates it with
`truncate_text`, which appends a plain-text marker:

```python
# apps/evidence_synth/handler.py:894-899
if tab_label:
    # Full authoritative state (doc-cache/ledgers included) in the tab so
    # the next execute can read it; capped JSON string as tab param.
    tab_state = truncate_text(json.dumps(new_state, ensure_ascii=False), max_chars=8000)[0]
    result["_update_tabs"] = [{"app_id": _APP_ID, "tab_label": tab_label,
                               "params": {_STATE_KEY: tab_state, "agent_id": agent_id}}]
```

```python
# apps/research_loop/handler.py:847-851
tab_state = truncate_text(json.dumps(new_state, ensure_ascii=False, default=str),
                          max_chars=_STATE_CHARS)[0]   # _STATE_CHARS = 8000 (:26)
```

`truncate_text` (`apps/_lib/output.py:13-16`) returns `text[:keep] + "\n... [truncated] (N more chars)"`,
which is **not valid JSON**. The reader swallows the parse error and returns `{}`:

```python
# apps/evidence_synth/handler.py:80-85 (_as_obj), :89-94 (_load_state)
try:
    data = json.loads(data)
except (ValueError, TypeError):
    return {}, "value must be a valid JSON object"
```

The state is routinely larger than the 8000-char cap: `evidence_synth` permits
`max_docs=30` with `doc_chars` up to 20000 and caches each doc's cleaned text
(`apps/evidence_synth/handler.py:195-212,204-207,795-799`) — up to ~600 KB of JSON;
defaults (30 x 2000 chars) exceed the cap after ~4 docs. `research_loop` stores the
full prior result in `state["last"]` (`apps/research_loop/handler.py:772-785`), also
exceeding 8000 after a few modes.

Reproduction (pure stdlib, mirrors the echo + `_lib/output.py:13-16` + `_as_obj`): a
realistic 20-doc state produced 40,825 JSON chars; the echoed param was 8,019 chars
ending in `...\n... [truncated] (32841 more chars)`; `json.loads` raised
`JSONDecodeError: Invalid control character` and `_load_state` returned `{}`.

Consequences a human can observe in the simulator: open a labeled `evidence_synth` tab,
cache several docs via `locate`, then run `list` — the tab's state param is a broken
fragment, `generate_evidence_synth_interface` renders empty/"not executed yet", and the
next `execute` silently falls back to the process-global `_STATE`
(`apps/evidence_synth/handler.py:887-890`; `research_loop:840-843`). Clear that global
(process-restart equivalent, tab/DB untouched) and all state visibly sitting in the tab is
lost. The `_STATE` fallback has no `tab_label` guard (unlike `answer:866` /
`relevance_score:426`), so a *new* labeled tab also inherits another tab's global state.

## Why it matters (vision link)

Violates VISION.md:3-4 ("An agent's whole world is its open tabs; every turn the world is
rebuilt from `generate_interface()`"), :22-23 ("a human must always be able to step into
the agent's shoes"), and :35-36 ("vision breaks: ... anything a human can't observe via
the simulator"), plus agent.md:20 ("State is tabs, not transcript"). The "source of truth"
tab is not actually a source of truth — it is unreadable.

## Suggested fix

App-shaped, no core edits: store the state param as a JSON *object* (as
`temporal_audit:670`, `search_pool:540`, `relevance_score:446` already do) instead of a
hand-truncated JSON string. If a hard bound is required, round-trip a lossless bounded
projection (counts + last N rows) plus an explicit `state_truncated` flag — never a
mid-string `truncate_text` with a marker. Add the `tab_label` guard on the `_STATE`
fallback so a fresh labeled tab reads empty rather than inheriting another tab's global
state. Observe with `tests/sim_observe.py`: seed >8000 chars of docs, clear the module
`_STATE`, confirm the next execute recovers the same doc count from the tab.

## Builder notes

Fixed newest-first on `build/test` (one issue this run). App-shaped, no core edits,
no `apps/_lib/` edits.

- `apps/evidence_synth/handler.py` + `apps/research_loop/handler.py`: the
  labeled-tab `_update_tabs` params now store the authoritative state as a JSON
  **object** (`new_state`) instead of `truncate_text(json.dumps(...))`. The
  truncation marker made the persisted param invalid JSON, so `_load_state`
  swallowed the parse error and silently reloaded `{}`, losing the source-of-truth
  tab. Matches the established pattern in `answer`, `relevance_score`,
  `temporal_audit`, `search_pool` (store object, not hand-truncated string).
- Both handlers: added the `not tab_label` guard on the module `_STATE` fallback
  so a fresh labeled tab reads empty instead of inheriting another tab's
  agent-scoped global state (matches `answer:866`).
- `_load_state` already accepts dict-or-string, so pre-existing string states
  remain readable (backward compatible).

Observed via simulator (`python3 -P /tmp/opencode/observe_240.py`): seeded 6 docs
(~40k JSON chars) into labeled ES tab — tab `doc_state` is now a dict with all 6
docs; after clearing module `_STATE`, `list` still reports 6 docs; fresh tab ES2
reports 0. `research_loop` tab `loop_state` is a dict, survives global wipe, and
a fresh tab reads empty.

Verification: `python3 tests/sim_observe.py` exit 0;
`python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
→ 22 passed (no new failures).

Commit: `fix: #240 round-trip tab-authoritative state as JSON object`

