# [P2] run_compose writes state_json three times on every labeled execute (top-level result + two copies in tab params)

- Status: done
- Area: waste
- Found: 2026-11-28 by cognithor-audit (issue-finder run)
- App/core paths:
  - `apps/run_compose/handler.py:167-168` — `_state_str(state)` caps at 12,000 chars via `_json_line(state, 12000)`.
  - `apps/run_compose/handler.py:196-201` — `_result()` sets `state_json` on **every** result (`'state_json': _state_str(state) if state is not None else ''`).
  - `apps/run_compose/handler.py:796-801` — `execute()` builds `stored = {k: v for k, v in result.items() if not k.startswith('_')}` — `state_json` does not start with `_`, so it is copied into `params.result` — then writes the same string again as `params.state_json`, while the top-level `result` still carries it.
  - `core/app/app_manager.py:610-620` — `_interface_render_key()` `json.dumps`es the full params dict (both copies) on every context rebuild.

## Problem

On a labeled tab, one capped `state_json` string is emitted three times per `execute`, and all three live in the persisted tab params / returned result:

```python
# apps/run_compose/handler.py:796-801
result = execute_run_compose(p, self)            # _result() already set result['state_json']
if tab_label and result.get('success'):
    stored = {k: v for k, v in result.items() if not k.startswith('_')}
    #                          ^ state_json survives here (copy #2)
    result['_update_tabs'] = [{'app_id': _APP_ID, 'tab_label': tab_label,
        'params': {'result': stored,
                   'state_json': result.get('state_json', ''),  # copy #3
                   'agent_id': agent_id}}]
# copy #1 remains at result['state_json'] in the returned dict
```

Observed directly on this checkout with the real `RunComposeHandler.execute()` and a stub ctx (a `route/set` result with a 6k-char branch blob, `cl100k_base`):

```
success: True
state_json chars: 6213
top-level result has state_json: True
tab.params keys: ['agent_id', 'result', 'state_json']
tab.params.result has state_json: True
values equal top-level: True True
tokens/copy: 1562  ->  2 redundant copies ~= 3124 tokens wasted per execute
```

At the documented `_state_str` cap (12,000 chars ≈ 3,000 tokens), the two extra copies cost ~6,000 tokens per execute. Because the duplicated blobs live in `agent_open_apps.params`, `_interface_render_key()` re-serializes and SHA-256-hashes both copies on every rebuild — two builds per turn in production (issue #451 makes the same point for the plan apps). The interface (`generate_run_compose_interface`, `apps/run_compose/handler.py:793-795`) never renders `state_json`, so none of this duplication buys the human observer anything.

This is the next disjoint app in the established per-app `state_json`-echo family. #367 (`api_diff`), #376 (`recipe_book`), #378 (`repo_map`) and #380 (`run_control`) each name their own app; **none names `run_compose`**. #451 targets `plan_rehearsal`/`plan_validate` and a different `max_chars`-multiplier bug. A grep of `issues/*run_compose*` finds only #122/#129/#131/#132/#158/#196/#201/#233/#272/#273/#379/#448 — coercion, leverage, config and drift issues, not the state echo. `run_compose` is strictly worse than #380's `run_control`: its `stored` filter lacks `k != 'state_json'`, so the tab params carry **two** copies rather than one.

## Why it matters (vision link)

`VISION.md:24-26` — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." `VISION.md:33` names "duplicate context" as the waste lens, and `VISION.md:22-23` requires a human to step into the agent's shoes — a multi-kilobyte invisible blob dominating the render key is not a state a human can meaningfully observe. The fix stays inside `RunComposeHandler.execute`, so it honors `VISION.md:12-15` extension-only growth with no core edit.

## Suggested fix

App-local only; no core and no `apps/_lib/` edits. In `RunComposeHandler.execute` (`apps/run_compose/handler.py:796-801`), make the tab authoritative and emit exactly one copy:

```python
if tab_label and result.get('success'):
    sj = result.pop('state_json', '')   # remove the top-level echo
    stored = {k: v for k, v in result.items()
              if not k.startswith('_') and k != 'state_json'}
    result['_update_tabs'] = [{'app_id': _APP_ID, 'tab_label': tab_label,
        'params': {'result': stored, 'state_json': sj, 'agent_id': agent_id}}]
```

Keep the single `params.state_json` write so `_state_from` still transplants the authoritative copy back on the next execute, and keep the `if tab_label and success` guard so tab-less/offline callers retain the field. Leave the interface, manifest, `config_schema` and all result-row caps unchanged.

Verify by observation, not assertion (`agent.md:27-42`): execute on an open labeled tab in `python -m cli_service.server -s` and read the returned result with your own eyes — no top-level `state_json`, one copy in tab params; then execute tab-less and confirm `state_json` is still present. Run `python3 -m pytest tests/test_apps_run_compose.py -q`.

## Builder notes
single authoritative state_json copy in tab params, excluded from stored. batch-e1 65668e6.

