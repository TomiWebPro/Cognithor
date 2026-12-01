# [P1] Non-dict `_open_tabs` spec raises AttributeError and aborts the whole tab-ops batch

- Status: done
- Area: vision
- Found: 2026-11-30 by cognithor-audit (issue-finder)
- App/core paths:
  - `core/app/app_manager.py:932-946` — `process_tab_operations`: the `_open_tabs` loop calls `tab_spec.get(...)` with no type guard, and its `try/except` catches only `ValueError` (`:945`)
  - `core/agent/runner.py:903` and `sim_agent_service/simulator.py:291-292,672` — both dispatch paths funnel every app result through this method (`agent.md:38-42`)
  - `tests/test_core_tab_ops_malformed_state_smoke.py:62-80` — `@pytest.mark.xfail` pins the symptom for `bad_spec` in `["bad", None, 42, ["x"]]`; no open issue references this test
  - Distinct from open #260 (`issues/260-app-emitted-update-tabs-reserved-key-bypass.md`) — that covers the separate `_update_tabs` loop's malformed **params** and forged harness keys; this is the `_open_tabs` loop's malformed **spec entry** (`app_manager.py:933-946`)

## Problem

`AppTabManager.process_tab_operations` treats every `_open_tabs` element as a
dict, but the only guard is around `open_app`'s `ValueError`:

```python
# core/app/app_manager.py:933-946
for tab_spec in result.get("_open_tabs", []):
    try:
        self.open_app(
            agent_id=agent_id,
            app_id=tab_spec.get("app_id", ""),      # AttributeError if tab_spec is not a dict
            tab_label=tab_spec.get("tab_label"),
            params=tab_spec.get("params"),
        )
    except ValueError as e:                          # catches only ValueError
        logger.warning("Rejected app-emitted _open_tabs request: %s", e)
```

A non-dict entry (`"bad"`, `None`, `42`, `["x"]`) makes `tab_spec.get(...)`
raise `AttributeError`, which the `except ValueError` cannot catch. The
exception escapes the loop, so:

1. every later valid `_open_tabs` entry in the same batch is skipped, and
2. the `_update_tabs` loop at `:947-955` never runs at all.

Because both the production runner (`runner.py:903`) and the simulator
(`simulator.py:672`) call this same funnel, the agent's tab world is silently
truncated on both paths: tabs the handler asked to open never appear, later
update payloads are never applied, and no error line reaches the agent's
context. The repository's own xfail test at
`tests/test_core_tab_ops_malformed_state_smoke.py:62-80` asserts the expected
behavior (`len(after) == before + 1`, label `["valid"]`) and records the crash
as an unfixed product bug.

This is reachable whenever a handler builds `_open_tabs` from a list it did not
type-check — the extension-only model (`agent.md:25`, `COORDINATION.md:4-6`)
expects new apps to be added without core edits, so a builder composing tab
specs from model-supplied step/recipe data (as `apps/workflow/handler.py:197-203`
does for its own list) can trip it.

## Why it matters (vision link)

`agent.md:38-42` binds the simulator/runner contract: both paths must funnel
through `AppTabManager.process_tab_operations` so a human can step into the
agent's shoes. Here a single malformed element silently discards the rest of
the world mutation on **both** paths with no cause line, so the human sees tabs
missing and cannot tell why. `VISION.md:22-23` requires every app to be
human-drivable/observable through the simulator, and `VISION.md:26-27` requires
safe-by-default behavior; an unguarded core mutator that aborts mid-batch
violates both. The fix belongs in core (the funnel is shared), which is the
sanctioned exception described in open #353.

## Suggested fix

1. At the top of the `_open_tabs` loop (`app_manager.py:933`), skip non-dict
   specs with a warning and `continue`, so one bad element cannot abort later
   valid opens or the `_update_tabs` loop:
   `if not isinstance(tab_spec, dict): logger.warning(...); continue`.
2. Apply the same `isinstance(tab_spec, dict)` guard to the `_update_tabs` loop
   (`:947`) — it also calls `tab_spec.get(...)` unguarded and shares the
   batch-abort failure mode (complements, does not duplicate, #260's params fix).
3. Observe, don't assert: in `python -m cli_service.server -s`, drive a handler
   that emits `_open_tabs = ["bad", {"app_id": ..., "tab_label": "valid"}]`
   plus a trailing `_update_tabs`, and READ the rebuilt context — the valid tab
   must open and the trailing update must apply. Run `tests/sim_observe.py` and
   read the full output; flip the xfail at
   `tests/test_core_tab_ops_malformed_state_smoke.py:62` to a passing smoke.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

