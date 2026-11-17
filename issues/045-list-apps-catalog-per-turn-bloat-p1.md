# [P1] `__list_apps__` renders verbose static app catalog every turn (per-turn context bloat)

- Status: open
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `core/app/list_apps.py:15-44` (`generate_interface` emits multi-line header/help plus 5 lines per installed app on every render)
  - `core/app/app_manager.py:463-471,511-520,545-577` (`refresh_interfaces` regenerates all open tab interfaces and `get_agent_context` rebuilds full context every turn)

## Problem
The persistent `__list_apps__` system tab regenerates a verbose, mostly-static catalog on every context rebuild:

```python
# core/app/list_apps.py:25-42
lines = [f"[Available Apps]{label}", ""]
lines.append("  Use {open_app:\"...\"} to open an app.")
lines.append("  Batch: [{open_app:\"...\"}, {close_tab:\"...\"}]")
...
for ia in installed:
    ...
    lines.append(f"  {app.app_id}")
    lines.append(f"    {app.name}")
    lines.append(f"    {desc}")
    lines.append(f'    {{open_app:"{app.app_id}"}}')
    lines.append("")
```

For N installed apps this produces header/help plus ~5 lines per app each turn, even when the catalog/config has not changed. Because context is rebuilt every turn, this static payload is paid repeatedly and grows linearly with app count.

## Why it matters (vision link)
`VISION.md`: "Lean and fast: context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." and "Waste: verbose interfaces, untruncated listings, duplicate context." Persistent system tabs are always present, so catalog verbosity directly reduces budget available for task-relevant tabs.

## Suggested fix
App-shaped, one-session fix in `core/app/list_apps.py` (no core redesign):
1. Compact rendering to one line per app with essential info (e.g. `app_id - short name: short desc` or include open hint inline) and a single concise header/usage line; keep command forms parseable/observable (`open_app`).
2. Truncate long descriptions to a small fixed budget and omit redundant blank lines/repeated command templates where the id already implies `{open_app:"<id>"}`.
3. (Inventive optimization nobody asked for) cache the formatted catalog string per `(agent_id, installed app ids/config fingerprint)` and reuse it across renders until the installed/enabled set changes, avoiding repeated string building/registry lookups on every turn.
4. Observe before/after in `python main.py -s` that the Available Apps tab remains usable/human-observable but contributes far fewer repeated tokens per turn.

## Builder notes
(leave empty; builder fills in what it did + commit)
