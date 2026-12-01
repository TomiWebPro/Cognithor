# [P2] `data_profile` emits an invalid-JSON `Next: load_params` handoff and re-renders it every turn (~1.5k tokens at max config)

- Status: done
- Area: waste
- Found: 2026-11-28 by cognithor-audit (run #issue-finder-2026-11-28)
- App/core paths:
  - `apps/data_profile/handler.py:74-85` — `_json_line()` serializes with `json.dumps` and then hard-caps the *serialized string* with `truncate_text(..., marker="...")`, cutting mid-token.
  - `apps/data_profile/handler.py:429` — `load_params = _json_line({"op": "load", "name": name, "rows": clean_rows}, max_chars * 12)` — up to 12,000 chars at the declared `_HARD_MAX_CHARS = 1000` (`:31`).
  - `apps/data_profile/handler.py:478-479` — the whole string is appended verbatim as `Next: {r['load_params']}` and rendered on every rebuild.
  - `apps/data_profile/handler.py:493` — the only guard is `truncate_lines(text, max_lines=50, max_chars=10000)`, a whole-interface character budget; `apps/_lib/output.py:19-37` caps total chars, not line width, so one ~9.7k-char line survives intact.
  - `core/app/app_manager.py:1136,1191` — every open tab is re-rendered on each context build, so the cost is paid every turn.

## Problem

`data_profile`'s cross-app handoff is the `load_params` JSON the tab tells the agent to paste into the next `load` execute. `_json_line` caps the serialized JSON *after* dumping, so whenever the cleaned rows exceed the budget the result ends mid-string with a `...` marker — it is not valid JSON before it even reaches the interface, and the interface's second cap makes it worse. Measured with the real `execute_data_profile` / `generate_data_profile_interface` on this checkout (20 rows with a 700-char note field), `json.loads()` on both the stored handoff and the rendered `Next:` fragment:

| `max_chars` | generated `load_params` | JSON valid? | rendered chars | longest line |
|---:|---:|---|---:|---:|
| 200 (default) | 2,418 | **no** | 2,672 | 2,426 |
| 500 | 6,018 | **no** | 6,272 | 6,026 |
| 1,000 (hard max) | 12,018 | **no** | 10,070 | 9,738 |

At the hard max the rendered interface is ~1,496 tokens (cl100k) paid on **every** turn, and the `Next:` line ends with `Unterminated string starting at line 1 column 9716` — so the affordance is simultaneously expensive and unusable. The failure is not a rare extreme: it occurs at the default cap as soon as a few long cell values are present, and `_clean_cell` (`:57-71`) allows each cell up to `max_chars` characters, so `max_chars * 12` is exceeded by ordinary input.

## Why it matters (vision link)

`VISION.md:24-26` — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." `VISION.md:33` lists untruncated listings and duplicate context as the waste lens. `VISION.md:22-23` requires a human to be able to step into the agent's shoes: a `Next:` line that says "paste this" but emits unparseable JSON breaks that rehearsal at the exact handoff point. The fix stays inside the app's renderer and execute result, so it fits `VISION.md:12-15` extension-only growth with no core edit.

Non-duplication:
- `issues/302-...` is the only other open `data_profile` render-adjacent issue; it concerns persisting/hashing the multi-megabyte `rows_state` dataset into tab params and explicitly says "Do not change the interface output". It does not mention `load_params` or the `Next:` line.
- `issues/372-...` is the 8-set `rows_state` registry cap no-op — different field and symptom.
- The invalid-JSON-handoff clusters `issues/382`, `issues/404`, `issues/407`, `issues/512` name five other apps and their own helper bodies; `data_profile` appears in none. `issues/500` (request-echo batch) and `issues/473` cover model-supplied *request* fields in disjoint app sets, not this app-generated handoff.
- No open issue or file under `issues/` contains the strings `load_params` or `planner_params`.

## Suggested fix

App-local only; no `core/` or `apps/_lib/` edit (the gate owns `_lib/`, `COORDINATION.md:19,24`).

1. Make `load_params` valid JSON by construction: cap/drop **fields or rows before serialization** in the `:429` call (e.g. progressively trim the tail of `clean_rows` and shorten cell values via the existing `_clean_cell`) until `json.dumps(...)` fits `max_chars * 12`; never slice the serialized string with `_json_line`.
2. Assert the shape during development: `json.loads(result['load_params'])` must succeed for representative inputs at `max_chars` 200, 500 and 1,000. Do not rely on a deterministic wording test in the repo (`agent.md:27-33`) — use this as a one-off check while observing.
3. At `:478-479`, render a compact but complete handoff: keep the full valid JSON only when it fits the interface budget; otherwise show a short, marked summary plus the exact command shape (`{"op":"load","name":...,"rows_json":"..."}`) instead of a truncated object. Pass an explicit `max_chars` to `truncate_lines` at `:493` so a future long line cannot consume the whole budget again.
4. Verify by observation, not assertion (`agent.md:27-42`): in `python -m cli_service.server -s`, profile rows with long values, read the tab interface with your own eyes, copy the `Next:` line into a `load` execute and confirm it parses and loads the rows. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

