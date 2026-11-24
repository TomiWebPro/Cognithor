# [P1] Embedded `open`/`close` command aliases accepted by runner are skipped by the simulator extractor

- Status: done
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17b)
- App/core paths:
  - `sim_agent_service/simulator.py:292-296` (`_RECOGNIZED_EMBEDDED_COMMANDS`)
  - `sim_agent_service/simulator.py:311-315` (membership gate in `_extract_embedded_commands`)
  - `core/agent/runner.py:190-196` (runner `recognized` set includes `open`/`close`)
  - `core/agent/runner.py:403-407` (runner dispatch handles `("open_app","open")` / `("close_tab","close")`)

## Problem

The simulator's free-form/embedded command recognizer omits the `open` and `close`
aliases that the production runner accepts and dispatches:

```python
# sim_agent_service/simulator.py:292-296
_RECOGNIZED_EMBEDDED_COMMANDS = {
    ..., "execute", "run", "open_app", "close_tab",
}   # no "open" / "close"

# core/agent/runner.py:190-196
recognized = {..., "execute", "run", "open_app", "close_tab", "open", "close"}
# core/agent/runner.py:403-407
elif command in ("open_app", "open"): self._do_open_app(...)
elif command in ("close_tab", "close"): self._do_close_tab(...)
```

So an embedded command in the production wire format that uses the canonical
short form — e.g. free text containing `{"command":"open","app_id":"..."}` or
`{"command":"close","tab_id":"..."}` — is extracted and executed by
`AgentRunner`, but `_extract_embedded_commands` in the simulator drops it and
`_dispatch` falls back to "Nothing matched with the available command".
The simulator's own help text (`simulator.py:817-818`) documents `open`/`close`
as command names, so it advertises a form its embedded path then rejects.

This is a residual of #032 (its builder notes enumerate the set without
`open`/`close`) and is distinct from #060 (structured `open_app`/`close_tab`
command names) and #111 (shared input normalizers, not set membership).

## Why it matters (vision link)

VISION.md:32 flags simulator-vs-runner acceptance drift; `agent.md:39-43` makes
the simulator the contract ("a human must always be able to step into the
agent's shoes", `_dispatch` must accept exactly what `AgentRunner` accepts).
A human replaying the exact model text the runner executes cannot reproduce the
tab change in `python main.py -s`, breaking the human-simulation loop.

## Suggested fix

Add `"open"` and `"close"` to `_RECOGNIZED_EMBEDDED_COMMANDS` in the simulator
so its membership set matches the runner's `recognized` set exactly. Prefer
deriving both sets from one shared constant in `core/agent/command_input.py`
(also the home of the #111 normalizers) to prevent future drift. Verify by
observing in `tests/sim_observe.py` that embedded `open`/`close` commands open
and close tabs and surface context, matching the runner's visible outcome.

## Builder notes
Closed by cognithor-test-fix (branch `build/test`, 2026-11-24). The behavior fix
had already landed in an earlier run and was verified here — no simulator/runner
code was rewritten in this run (no duplicate work):

- Behavior fix (commit `ca00e278bb5d91faaa2e1ee11d5acab37e9570ae`, `fix: simulator-embedded-normalizers`, issue #111): `sim_agent_service/simulator.py` now applies the shared `core/agent/command_input.py` normalizations inside `_extract_embedded_commands` and adds the canonical `open` / `close` names to `_RECOGNIZED_EMBEDDED_COMMANDS`, mirroring the runner's `recognized` set (`core/agent/runner.py:343-349`). Embedded `{"command":"open",...}` / `{"command":"close",...}` in free-form model text is now extracted and dispatched on both paths.
- Regression guard already present (commit `5d7195ea24f80740276cf13a5524807ac926c3c5`, `test: add embedded-command parity regression smoke`): the `test_embedded_open_alias_opens_tab_in_both_paths` xfail for #117 was removed and replaced with an unmarked state-parity smoke.
- Added in this run: complementary `test_embedded_close_alias_closes_tab_in_both_paths` in `tests/test_core_parity_state.py` — drives an embedded `open` alias then an embedded `close` alias (by `tab_id`) through both `dispatch` and `AgentRunner._handle_commands_in_order` and compares the resulting tab state. The prior guard covered only `open`; this closes the `close` half of the issue. No app dirs, `core/`, `apps/_lib/`, README.md, BATCH-QUEUE.md or `queues/` touched; no `_lib` request needed.

Observed: a standalone both-path harness printed `### #117 embedded open alias: sim=True runner=True` and `### #117 embedded close alias: sim_closed=True runner_closed=True` (OBS_EXIT=0). Verify: `python3 tests/sim_observe.py` exit 0 (`OBSERVE SESSION COMPLETE`; `#111 embedded '*'` all `simulator_opened=True runner_opened=True`), `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new failures vs baseline, `python3 -m pytest tests/test_core_parity_state.py -q` → 3 passed / 2 xfailed (pre-existing drifts). Closing commit: `fix: 117-embedded-open-close-skipped-by-simulator`.
