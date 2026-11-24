# [P1] Tab affordances render invalid unquoted command shortcuts (`{close_tab:...}`, `{open_app:...}`)

- Status: done
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `core/app/app_manager.py:211-219` (`_generate_interface` injects close tag for non-persistent tabs)
  - `core/app/list_apps.py:27-28,41` (`ListAppsHandler.generate_interface` help/batch hints and per-app open affordance)
  - `apps/app_requirement_explaination.md:124` (documents unquoted `{close_tab:"abc123"}` form)

## Problem
The harness renders command shortcuts with unquoted keys, which are not valid JSON and cannot be parsed by the brace-delimited `json.loads` command parser used by both runner and simulator:

```python
# core/app/app_manager.py:211-219
if tab_id and not is_persistent:
    close_tag = f'{{close_tab:"{tab_id}"}}'   # -> {close_tab:"abc123"}
    ...
```

```python
# core/app/list_apps.py:27-28,41
lines.append("  Use {open_app:\"...\"} to open an app.")
lines.append("  Batch: [{open_app:\"...\"}, {close_tab:\"...\"}]")
...
lines.append(f'    {{open_app:"{app.app_id}"}}')  # -> {open_app:"list_directory"}
```

These strings appear in the agent's rebuilt context every turn (close tag on every ephemeral tab header; open hints in the persistent Available Apps tab). Agents that copy the displayed affordance emit malformed JSON and the command will not be recognized/executed. The protocol expects quoted JSON keys (e.g. `{"command":"close_tab","tab_id":"..."}` or shortcut `{"close_tab":"..."}`) as shown in handler help text elsewhere.

## Why it matters (vision link)
`VISION.md`: "every app human-drivable through the simulator... a human must always be able to step into the agent's shoes" and "Lean and fast... every wasted token in `generate_interface()` is paid on EVERY turn." Showing unusable command syntax in the live world breaks observability/operability and causes wasted turns/errors, especially for small local models that rely on visible affordances (`agent.md`: brace-parsed text works with any provider). This is a protocol-affordance drift between what the harness displays and what `AgentRunner`/simulator accept.

## Suggested fix
Normalize rendered affordances to valid, parseable JSON shortcuts (app-shaped where possible; core touch limited to display strings):
1. In `core/app/app_manager.py:212`, emit a valid shortcut, e.g. `close_tag = f'{{"close_tab":"{tab_id}"}}'`, so every ephemeral tab header shows copyable JSON.
2. In `core/app/list_apps.py:27,28,41`, replace unquoted hints with valid forms (e.g. `Use {"open_app":"..."}` / batch `[{"open_app":"..."}, {"close_tab":"..."}]` and per-app `{"open_app":"<id>"}`) consistent with runner/simulator shortcut normalization.
3. Update `apps/app_requirement_explaination.md:124` (and any other doc examples found by grep) to match the corrected syntax.
4. Do not change command parsing semantics; only fix displayed strings. Verify by observing in `python main.py -s` that copied close/open shortcuts execute successfully and no unquoted-key affordances remain in rebuilt context.

## Builder notes
Fixed in commit `e5539bc` (`fix: 091-unquoted-command-shortcuts-in-tab-affordances-p1`).
Rendered all displayed command shortcuts as valid, copyable JSON with quoted keys;
no command-parsing semantics changed.

- `core/app/app_manager.py` — ephemeral-tab close tag now `{"close_tab":"<id>"}`
  (was `{close_tab:"<id>"}`), so a human copying the affordance emits JSON the
  brace/`json.loads` parser executes.
- `core/app/list_apps.py` — `[Available Apps]` header hint, batch example and
  per-app open affordance now `{"open_app":"<id>"}` /
  `[{"open_app":"<id>"},{"close_tab":"<id>"}]` (previously unquoted keys).
- `core/core_explanation.md:197` and `apps/app_requirement_explaination.md:124`
  — doc examples updated to the corrected quoted syntax.

Verified: `python3 tests/sim_observe.py` EXIT=0 with `OBSERVE SESSION COMPLETE`;
post-fix context shows quoted affordances and **0** unquoted `{open_app:`/`{close_tab:`
forms (baseline had them on every ephemeral tab header + every catalog row).
`python3 -m pytest tests/test_apps_file_search.py -q` → `3 passed`, byte-identical
to baseline (no new failures). Hard rules respected: no `apps/_lib/`, README.md,
BATCH-QUEUE.md or `queues/` edits; no dept-owned app dirs touched; committed
locally on `build/test`, nothing pushed.
