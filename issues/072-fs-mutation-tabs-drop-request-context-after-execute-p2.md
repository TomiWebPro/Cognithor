# [P2] FS mutation app tabs lose original request context after execute (weaker simulator observability)

- Status: done
- Area: vision
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `apps/write_to_file/handler.py:38-55,83-91`
  - `apps/edit_file/handler.py:81-110,131-140`
  - (contrast) `apps/read_from_file/handler.py:53-80,105-115` and `apps/list_directory/handler.py:68-95,121-130`

## Problem
Some app handlers update tab params on execute with only `{"result": ...}`, discarding the original request fields that `generate_interface` uses for its "request/target" section. After a successful execute, the persisted tab state no longer carries the pre-execute request context, so rebuilt interfaces can omit useful human-observable details.

Concrete refs:
- `apps/write_to_file/handler.py:38-46` renders `Target file` from `params.get("filePath")`; `handler.py:83-91` sets `_update_tabs` params to `{"result": result}` (no `filePath`/content metadata), so the request line can disappear after execute even though `result` contains `path`.
- `apps/edit_file/handler.py:81-95` renders `Target file` from `params.get("filePath")`; `handler.py:131-140` stores only `{"result": result}`.
- `apps/read_from_file/handler.py:105-115` and `apps/list_directory/handler.py:121-130` also persist result-only params (request fields like `filePath`/`path` are not preserved alongside result), though result often includes the resolved path.

This is a small but avoidable loss of stable context in the tab state that humans inspect turn-by-turn in the simulator.

## Why it matters (vision link)
`VISION.md` states "Every app human-drivable through the simulator (`python main.py -s`): a human must always be able to step into the agent's shoes" and values observability of agent state. Tab interfaces should consistently show what was requested and what happened; dropping request context on update makes post-execute state less self-describing without changing core semantics.

## Suggested fix
App-local, one-session fix (no core change expected):
1. When building `_update_tabs` params in affected handlers, preserve essential request fields alongside the stored result (e.g. keep `filePath`/`path`/operation-relevant inputs as needed, but do not persist bulky payloads like full write content or large previews).
2. Update `generate_interface` to prefer explicit request fields and fall back to result fields so pre/post-execute views remain clear and compact.
3. Apply consistently to `write_to_file` and `edit_file` (and optionally align `read_from_file`/`list_directory`) while keeping per-turn interface bloat minimal.
4. Verify by observing an open→execute→see flow in `python main.py -s` that target/request remains visible after execution.

## Builder notes
Fixed app-locally, no core change. Added a small `_tab_params_for_result()` in
`write_to_file`, `edit_file`, `read_from_file` and `list_directory` handlers:
`_update_tabs` now persists the original request fields (`filePath` / `path`,
plus `offset` / `max_chars` for `read_from_file`) alongside a compact result,
while stripping internal `_` keys (including the self-referential
`_update_tabs`) and never persisting bulky payloads (write/edit bodies).
Each `generate_interface()` now prefers the explicit request field and falls
back to the result path, so pre/post-execute views stay self-describing even
for tabs persisted before this fix.

Because builders may not edit `apps/_lib/`, the four local copies are stand-ins
for a shared primitive; a `request_aware_tab_params` request was appended to
`proposals/_lib-requests.md` for gate to land later.

Verified by observation: `python3 tests/sim_observe.py` exits 0 (read full
output: labeled-tab list_directory, write→read roundtrip and edit_file tab all
healthy); `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed;
the four affected app smoke suites → 12 passed. A direct open→execute→refresh
observation confirmed the `Target file` / `Requested file` / `Requested path`
line survives execute in all four tabs.

Code commit: `90227c9` (`fix: 072-fs-mutation-tabs-drop-request-context-after-execute-p2`).
