# [P0] Simulator rejects `open_app`/`close_tab` command names accepted by production runner

- Status: done
- Area: drift
- Found: 2026-11-16 by cognithor-audit
- App/core paths:
  - `sim_agent_service/simulator.py:327` (`_RECOGNIZED_EMBEDDED_COMMANDS` includes `open_app`, `close_tab`)
  - `sim_agent_service/simulator.py:445-463` (`_dispatch` handles `command in ("open",)` and `command in ("close",)` only; no handling for `open_app`/`close_tab`)
  - `sim_agent_service/simulator.py:255-256` (`_SHORTCUTS` maps shortcut keys `open_app`/`close_tab` to `open`/`close`, but `{"command":"open_app",...}` is not normalized)
  - `core/agent/runner.py:471` (`_handle_app_commands` accepts `execute`, `run`, `open_app`, `close_tab`)
  - `core/agent/runner.py:483-486` (dispatches `open_app`/`close_tab` to `_do_open_app`/`_do_close_tab`)

## Problem
Production `AgentRunner` treats app/tab commands with `command == "open_app"` and `command == "close_tab"` as valid operations in brace-delimited command blocks (`core/agent/runner.py:471,483-486`) and executes them via `_do_open_app` / `_do_close_tab`.

The simulator does not accept the same command names consistently:
- Embedded/free-form parsing recognizes `open_app` and `close_tab` as extractable commands (`sim_agent_service/simulator.py:327`), so blocks like `{"command":"open_app","app_id":"list_directory"}` are extracted.
- But `_dispatch` only routes `command in ("open",)` and `command in ("close",)` (`sim_agent_service/simulator.py:445,455`). A recognized/extracted `open_app` or `close_tab` command therefore falls through to the unknown-command path and is rejected instead of opening/closing a tab.
- Structured top-level JSON objects using `{"command":"open_app",...}` / `{"command":"close_tab",...}` are also not normalized into `open`/`close` (shortcut normalization only triggers on the presence of `open_app`/`close_tab` as alternate shortcut keys, not the `command` value), so the same rejection occurs outside embedded mode.

Result: command forms accepted by production are rejected by the simulator, despite the simulator parsing pipeline appearing to recognize them.

## Why it matters (vision link)
`VISION.md` and `agent.md` (Testing rules, binding): "The simulator is the contract. `sim_agent_service/simulator.py` `_dispatch` must always accept exactly what production `AgentRunner` accepts..." and "a human must always be able to step into the agent's shoes." Drift in accepted command vocabulary makes simulator observations untrustworthy and blocks humans from reproducing/validating real agent behavior (P0).

## Suggested fix
Align simulator command acceptance with runner for these forms in one session (prefer minimal, shared semantics):
1. In `sim_agent_service/simulator.py` `_dispatch`, treat `open_app` as an alias of `open` and `close_tab` as an alias of `close` (e.g. include them in the existing command checks or normalize the command string before dispatch) so both embedded and structured inputs behave like production.
2. Ensure parameter handling matches existing open/close behavior (`app_id`, `tab_label`, `params` for open; `tab_id` for close) and that results, tab operations, past-action recording, and refreshed context mirror current simulator behavior for equivalent actions.
3. (Inventive, nobody asked for) Add/adjust a tiny normalization table for command-name aliases (`open_app`->`open`, `close_tab`->`close`, and keep existing `execute/run`) in one place used by dispatch so future accepted wire forms cannot silently drift between extractor and handler.
4. Observe via `python main.py -s` that `{"command":"open_app","app_id":"<valid app>"}` and `{"command":"close_tab","tab_id":"<open tab>"}` succeed the same way as `open`/`close`.

## Builder notes
- Aligned simulator command dispatch with production `AgentRunner` by normalizing `command` aliases `open_app -> open` and `close_tab -> close` in `sim_agent_service/simulator.py` `_dispatch` (applies to both structured and embedded/free-form extracted commands). Existing open/close parameter handling, results, tab operations, past-action recording, and context refresh remain unchanged.
- Observed: `python3 tests/sim_observe.py` completed successfully (full scripted human-simulation session). Targeted simulator dispatch observe: `{"command":"open_app","app_id":"list_directory","params":{"path":"."}}` returned `open` result with `status=opened` and context; `{"command":"close_tab","tab_id":"..."}` returned `close` result with `status=closed` and context. Embedded/free-form `text {"command":"open_app","app_id":"list_directory","params":{"path":"."}} text` also opened successfully.
- No queue item taken (open P0 issue existed). No commit created in this run. No app created/changed.
