# [P1] Handler `execute` returning a non-dict bypasses #047 fault-isolation and aborts the whole turn on both dispatch paths

- Status: done
- Area: vision
- Found: 2026-12-01 by cognithor-audit (issue-finder)
- App/core paths:
  - `core/agent/runner.py:1140-1174` (`AgentRunner._do_execute`) — `try: result = handler.execute(action)` / `except Exception as exc:` wraps **only** `handler.execute`; on a raised fault it builds `result = {...}` and `return`s early (skipping tab ops, `runner.py:1172`). `self.app_tab_mgr.process_tab_operations(result, agent_id)` at `runner.py:1174` runs **outside** that `try`, and `_handle_commands_in_order` does not wrap `_do_execute` (`runner.py:974-986`); `run()`'s outer `try` records `status="failed"` and **re-raises** (`runner.py:243-252`). No `isinstance(result, dict)` check anywhere. The `_do_execute` docstring promises "A buggy/runtime-failed handler must not abort the agent's turn (issue #047)."
  - `core/app/app_manager.py:945-994` (`AppTabManager.process_tab_operations`) — `for tab_spec in result.get("_open_tabs", []):` (`:946`) and `for tab_spec in result.get("_update_tabs", []):` (`:960`) call `.get(...)` on `result` assuming a `dict`. The `_update_tabs` per-entry `isinstance(tab_spec, dict)` guard (`:961-968`, issue #260) and the `_open_tabs` ValueError guard (`:953-957`, issue #034) never run because `result.get(...)` raises `AttributeError` first. `_json_persist_safe` / `compact_for_past_action` hardening does not apply (it runs after this point).
  - `sim_agent_service/simulator.py:659-684` — `_process_tab_operations(result, services, agent_id)` (`:684`) called in the `else` branch with no non-dict guard; `try`/`except Exception` wraps only `result = handler.execute(action)` (`:659-661`); `_process_tab_operations` -> `process_tab_operations` -> `result.get` raises uncaught (agent.md testing rule 3: simulator and runner must not drift).
  - `apps/_lib/output.py:41-49` (`compact_for_past_action`) — explicitly `if not isinstance(result, dict): ... return {"value": s}`; the `_do_execute` ordering (`process_tab_operations` first, `runner.py:1174`, then `result.get("past_action_summary")` `runner.py:1189`, then `compact_for_past_action(result)` `runner.py:1192`) means this defensive non-dict branch is unreachable for a handler that returns a non-dict, and `result.get(...)` at `runner.py:1189` would itself raise.
  - `core/app/app_manager.py:420-421` (`AppHandler.execute(params) -> dict`) — the contract requires `dict`, which is why **all 74 built-in apps** return dicts; but nothing enforces it at the dispatch boundary, and the handler-exception isolation of #047 does not cover a handler that returns instead of raises. Distinct from `issues/566` (non-dict **entry inside** `_open_tabs`, a dict `result`) and `issues/260` (non-dict entry inside `_update_tabs`, a dict `result`); here `result` itself is not a dict. Distinct from `issues/047` (handler **raises** -> converted; this is handler **returns** wrong type, no exception to catch) and `issues/180/309/418` (result *presence* / error *label* for a dict result).

## Problem

`_do_execute` isolates a handler that *raises* (issue #047): it converts the fault into `{"success": False, "error": "handler exception: ...", "app_id": ...}` and returns a compact, observable error, never applying tab operations "from a result that was never produced." But the symmetric case — a buggy/third-party handler that returns `None`, a `list`, a `str`, or any non-`dict` **without raising** — escapes that guard. `process_tab_operations` is called outside the `try`, and it unconditionally does `result.get("_open_tabs", [])` / `result.get("_update_tabs", [])`. `AttributeError` propagates; production `run()` marks the run `status="failed"` and re-raises (killing the agent turn); the simulator `_dispatch` lets it escape (killing the human rehearsal session). Both paths share the same `process_tab_operations` funnel, so there is no drift to rescue you.

Verified on current `main` two ways. (1) Direct funnel call:

```text
mgr.process_tab_operations(None, aid)  -> AttributeError 'NoneType' object has no attribute 'get'
mgr.process_tab_operations([], aid)    -> AttributeError 'list' object has no attribute 'get'
mgr.process_tab_operations('ok', aid)  -> AttributeError 'str' object has no attribute 'get'
mgr.process_tab_operations(42, aid)    -> AttributeError 'int' object has no attribute 'get'
```

(2) End-to-end with a real registered app (`list_directory`) whose `execute` is made to return `None` (no raise), driving `{"command":"execute","app_id":"list_directory","action":{...}}`:

```text
RUNNER _do_execute raised: AttributeError 'NoneType' object has no attribute 'get'      # core/agent/runner.py:1174 -> app_manager.py:946
SIMULATOR dispatch raised: AttributeError 'NoneType' object has no attribute 'get'      # simulator.py:684 -> app_manager.py:946
```

The repo's own hardening already assumes a non-dict `result` is possible: `compact_for_past_action(result)` (`apps/_lib/output.py:42-49`, reached at `runner.py:1192`) has an explicit `if not isinstance(result, dict)` branch, and `_json_persist_safe` coerces non-serializables — both are rendered dead for this input by the earlier `process_tab_operations` crash. And `_do_execute`'s only protection is `except Exception` around `handler.execute`, whose own comment says "A buggy/runtime-failed handler must not abort the agent's turn (issue #047)."

Growth is **extension-only** (`agent.md` line 25; `COORDINATION.md`: app = `manifest.py` + `handler.py`, "new capability ... zero core edits"; apps are not all in-repo). `AppHandler.execute` returns `-> dict`, but a builder app that accidentally returns `None`, forgets a `return`, returns a list, or returns a string on a code path is contract-violating-but-not-raising; `#047`/`#180` hardened the *raise* and *error-key* cases but not the *wrong-return-type* case. This breaks the human-simulation loop (a human can no longer "step into the agent's shoes"; a human-observed rehearsal aborts) and production identically.

## Why it matters (vision link)

- `agent.md` **Testing rule 3** (lines 38-42): `_dispatch` must accept exactly what production `AgentRunner` accepts and both must funnel through `AppTabManager.process_tab_operations`; "a buggy handler must not break the human-simulation loop." Both paths funnel through `process_tab_operations`, which assumes `result` is a `dict`, so a malformed app output aborts **both** at once — the failure mode #047 was built to prevent. **P0/P1-class** robustness break of the simulator-as-contract.
- `VISION.md:22-23` — every app human-drivable through the simulator; a human must always see what the agent sees. Here a single app returning `None` makes nothing observable: the session raises instead of showing a bounded error + refreshed context.
- `VISION.md:26-27` — safe-by-default; unhandled `AttributeError` from an untrusted/extension app output is not safe-by-default. `VISION.md:35-36` vision breaks / anything a human can't observe via the simulator.
- Vision extension-only growth (`VISION.md:11-15`, `agent.md` line 25): the design expects third-party apps added without core edits; the dispatch boundary should not trust every app to return a perfectly-typed `dict`.
- `apps/_lib/output.compact_for_past_action` already defends non-dict results (`apps/_lib/output.py:42-49`); `_do_execute`'s `_open_tabs`/`_update_tabs` siblings already defend non-dict **entries** (`#260`, `#566`); `#047` already defends handler **raises**. This is the remaining hole in the same funnel.

## Suggested fix

Core-local, one shared funnel; no app shape can patch a frozen shared harness. (Core is frozen per `VISION.md` line 12-13, but this is exactly the sanctioned shared-funnel hardening already done in `process_tab_operations`, `#047`, `#260`, `#566`, open `#353`.)

1. In `_do_execute`, **inside** the existing handler guard (or a new check immediately after `handler.execute` returns and before line `runner.py:1174`), require `isinstance(result, dict)`. If `result` is not a `dict`, reuse the `#047` error shape (`{"success": False, "error": "handler returned non-dict result: <type>", "app_id": app_id}` bounded to ~300 chars), record it like `execute_handler_exception`, **skip** `process_tab_operations` (as the raise path does), and return it as an observable result — do not raise. Mirror the identical guard in `sim_agent_service/simulator.py` `execute` branch so sim==runner. Keep a buggy `get_action_summary` / `result.get(...)` from re-crashing: compute `summary` defensively and only call `compact_for_past_action` on a dict.
2. Defense in depth at the funnel: make `AppTabManager.process_tab_operations` itself tolerate a non-dict `result` (`if not isinstance(result, dict): logger.warning(...); return`) before reading `_open_tabs`/`_update_tabs`, so **any** caller (not just `_do_execute`) and **both** dispatch paths cannot abort a turn. This composes with `#566` (non-dict `_open_tabs` entry) and `#260` (non-dict `_update_tabs` entry), which guard inside the lists, not `result`.
3. Do **not** silently coerce a non-dict result into a fake success; it must be an observable bounded error result + past action on both paths, and no tab operations applied from a result that wasn't produced (matching `#047`).

## Verification (observe, don't assert — agent.md rule 1)

No wording snapshots. Drive a throwaway app whose `execute` returns `None`, `[]`, `"ok"`, `42`, and a valid `{"success": true}` in sequence through `python -m cli_service.server -s` **and** `AgentRunner.run()`, READ the rebuilt `__past_actions__`, in-turn result, and context window: non-dict returns produce a compact observable error result on both paths, no `AttributeError`, no `status="failed"` re-raise, `_open_tabs`/`_update_tabs` from prior valid results still apply, valid dicts round-trip unchanged. Run `python3 tests/sim_observe.py`, `pytest -q tests/test_core_parity_execute_fault_smoke.py`, `pytest -q tests/test_core_parity_execute_failure_result_baseline.py`, `pytest -q tests/test_core_tab_ops_*`, `pytest -q tests/test_core_parity_*`.

## Non-duplication

Checked `issues/` (`ls`, `grep -riE "non-dict.*(execute|handler) result|execute result.*non-dict|handler returns non-dict|result not a dict|non-dict result"`, `grep -i non-dict`, `grep compact_for_past_action`, `grep trim_actions`); no open/done issue names a **non-dict `result` itself** reaching `process_tab_operations`. Not `#047` (handler raises; this is handler returns wrong type), `#260` (non-dict **entry in `_update_tabs`**; `result` still a dict; `result.get("_update_tabs", [])` itself unguarded), `#566` (non-dict **entry in `_open_tabs`**; `result` still a dict; per-entry guard not yet landed), `#180`/`#309`/`#418` (result presence/error label for a **dict** result), `#546` (shared tab-result rehydration helper for dicts), `#507` (tab-update cause hidden in past actions). The shared `apps/_lib.output.compact_for_past_action` non-dict branch exists but is ordered after the crash; `#527` shared-failure-result-builder is about a shared `_fail(...)`, not a dispatch-boundary type guard.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.
(leave empty; builder fills in what it did + commit)
