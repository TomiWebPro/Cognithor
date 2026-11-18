# [P1] `__list_apps__` renders verbose static app catalog every turn (per-turn context bloat)

- Status: done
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

Fixed on `build/fix`. Synced first with `git merge main` — fast-forward
(f542d5c..d60921a), no conflicts.

Selection: the three open P0s are all app-local in dept-owned dirs (#088
`fetch_url`/net, #095 `sqlite_query`/fs, #099 `python_sandbox`/dev) — off-limits
to the fix loop per COORDINATION.md hard rule 4 / dept ownership (same reading
as the preceding #042 fix). Older open P1s #015 (gate-owned `apps/_lib/`),
#023/#030/#031 (fs apps) are likewise out of scope. #045 is the oldest open P1
whose suggested fix lands in core-owned code, so it is worked here.

Change (`core/app/list_apps.py`, the only file touched for the fix):
- Collapsed the `__list_apps__` interface from a multi-line header/help block
  plus ~5 lines per installed app (id / name / full description / open hint /
  blank) to a single concise header line plus one line per app:
  `{open_app:"<id>"} - <name>: <short desc>`.
- Descriptions are whitespace-collapsed and capped at 80 chars with an ellipsis;
  blank lines and the repeated per-app command template were removed.
- The `{open_app:"<id>"}` command form is preserved inline (parseable by the
  shared brace parser and observable to a human in the simulator); the batch
  hint is kept once in the header. `execute()` is unchanged.

Scope note: this is core-owned system-tab content (there is no `apps/<id>/` for
`__list_apps__`), so no app-shaped alternative exists. No dept-owned app dir or
`apps/_lib/` was touched. Skipped the issue's optional "inventive" catalog
string cache: the app manager already has a per-turn render cache (#018), and
the bloat being fixed is the rendered text itself, which caching would not cut.

Verified (observe, don't assert) — `python3 tests/sim_observe.py`, exit 0, full
output read, ends `OBSERVE SESSION COMPLETE`, no tracebacks. Read the
`session start — context window` block before and after: the Available Apps
section went from `... (205 more lines)` to `... (43 more lines)`, i.e. ~245
lines down to ~83, with one `{open_app:"..."}` line per app still visible and
the catalog listing all 80 installed apps unchanged. All other app simulations
(list_directory, fetch_url, git, etc.) still reported success.

Commit: `fix: #045 compact __list_apps__ catalog to one line per app`
