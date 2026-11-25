# [P0] `open`/`open_app` with a null or non-string `app_id` aborts the production turn; the simulator returns an observable error

- Status: done
- Area: drift
- Found: 2026-11-24 by cognithor-test-audit (run #audit-2026-11-24)
- App/core paths:
  - `core/agent/runner.py:819-820` — `_do_open_app`: `app_id = cmd.get("app_id", "")` (explicit JSON `null` stays `None`)
  - `core/agent/runner.py:830-835` — calls `open_app(..., app_id=app_id, ...)` with no truthiness/type guard
  - `core/agent/runner.py:848` — `except ValueError as e` only; an `AttributeError` escapes
  - `core/agent/runner.py:166-170,214-223` — the exception escapes the command phase, the run is recorded as failed and re-raised: no assistant response, no rebuilt context
  - `core/app/app_manager.py:594-595,605` — `_is_system_app(app_id)` does `app_id.startswith("__")` → `AttributeError` on `None`
  - `sim_agent_service/simulator.py:234` — `app_id = args.get("app_id") or args.get("_raw")` → `None`
  - `sim_agent_service/simulator.py:247-248` — falsy short-circuit prevents the crash and returns `{"error": "App 'None' not found"}`
  - `sim_agent_service/simulator.py:500-507` — that error is emitted as a result payload, recorded as a past action and followed by a context refresh

## Problem

The two dispatch paths handle a present-but-falsy `app_id` on the open command differently. Production passes the raw value straight into the tab manager:

```python
# core/agent/runner.py:819-820, 830-835, 848
def _do_open_app(self, cmd: dict, agent_id: str) -> Optional[dict]:
    app_id = cmd.get("app_id", "")          # JSON null -> None (the default is not applied)
    ...
    tab_id, interface = self.app_tab_mgr.open_app(
        agent_id=agent_id, app_id=app_id, ...)
    ...
    except ValueError as e:                 # AttributeError is not caught
```

The very first thing `open_app` does is call `_is_system_app(app_id)`:

```python
# core/app/app_manager.py:594-595
def _is_system_app(self, app_id: str) -> bool:
    return app_id.startswith("__")
```

Verified on current `main`:

```
json.loads('{"command":"open","app_id":null}').get("app_id", "") -> None
AppTabManager._is_system_app(None) -> AttributeError: 'NoneType' object has no attribute 'startswith'
```

So `{"command":"open","app_id":null}` (also `{"command":"open_app","app_id":false}`) takes down the production turn — no response, no context rebuild, the run row is marked failed. The same command in the simulator is harmless:

```python
# sim_agent_service/simulator.py:234, 247-248
app_id = args.get("app_id") or args.get("_raw")
app = app_registry.get_app(app_id) if app_id and not app_id.startswith("__") else None
if app is None and not (app_id and app_id.startswith("__")):
    return {"error": f"App '{app_id}' not found"}
```

— which is surfaced as `{"type":"result","command":"open","data":{"error":"App 'None' not found"}}` and leaves the rehearsal alive. Even the non-crashing forms disagree: with `app_id` omitted, the runner records `{"error":"App '' not found in registry"}` (`app_manager.py:612`) while the simulator reports `"App 'None' not found"`.

Not the same as #034 (install/enable gating), #040/#021/#178/#180 (outcome recording/payload shape), #019 (execute vs system apps), #097 (self-referential labeled-tab execute crash) or #146 (reserved params) — none concerns a falsy/non-string `app_id` on the open path. Small local models emitting `null` for an absent app id are a first-class target (VISION.md:5-6).

## Why it matters (vision link)

agent.md "Testing rules" #3 (lines 38-42) is binding: "The simulator is the contract. `sim_agent_service/simulator.py` `_dispatch` must always accept exactly what production `AgentRunner` accepts … treat that as a P0 bug." VISION.md:32 names simulator-vs-runner divergence as a first-class audit lens, and VISION.md:22-23 requires a human rehearsing in the simulator to see what the agent will actually do. Here the human sees a clean refusal for a command that kills the production turn — the opposite of a faithful rehearsal.

## Suggested fix

Core-unavoidable (both endpoints are the harness contract, not app code), one session:

1. In `core/agent/runner.py:820`, coerce before use — `app_id = str(cmd.get("app_id", "") or "")` — or add an explicit falsy guard that returns the simulator's `{"error": "App '<id>' not found"}` before calling `open_app`. Catching `AttributeError` at `:848` is not sufficient: the guard must run before the call so the error is observable.
2. Align the error string with `sim_agent_service/simulator.py:248` and keep the success/past-action shapes unchanged. Consider sharing one `coerce_app_id` predicate in `core/agent/command_input.py` so the two paths cannot drift again.
3. Observe (don't assert) via `python -m cli_service.server -s` and a production-run trace: `{"command":"open","app_id":null}`, `false`, `""`, omitted, `"list_directory"` and `"__note__"` all produce the same visible result/past action in both paths; in particular the production session stays alive for the falsy cases.

## Builder notes
Fixed newest-first (build/test). Added a shared `coerce_app_id()` predicate to
`core/agent/command_input.py` that returns a usable non-empty string id or
`None` for `null`/`false`/`""`/omitted/non-string values. Both
`AgentRunner._do_open_app` and the simulator's `_handle_open` now run their
`app_id` through it: the runner rejects malformed ids *before* calling
`open_app` (so `_is_system_app` can no longer raise `AttributeError` and abort
the turn), emitting the same bounded `{"error": "App 'None' not found"}` payload
the simulator already surfaced, with the same past-action record. Valid string
ids (including system ids) pass through unchanged.

Observed with a scripted both-paths session: `null`, `false`, `""`, omitted,
`123`, `[...]` and `{...}` now all return the identical error on both paths and
neither session crashes; a valid app still opens. `python3 tests/sim_observe.py`
exits 0; `pytest tests/test_core_command_set_parity.py
tests/test_apps_file_search.py -q` = 22 passed (no new failures). One commit:
`fix: #207 coerce falsy/non-string app_id on both open paths`.
