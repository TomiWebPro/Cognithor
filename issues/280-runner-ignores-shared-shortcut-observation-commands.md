# [P0] Runner ignores the shared SHORTCUTS observation commands that the simulator executes (drift)

- Status: done
- Area: drift
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `core/agent/command_input.py:29-48` (`SHORTCUTS` table, single source of truth from #101)
  - `core/agent/command_input.py:106-120` (`normalize_item` rewrites shortcut keys to `{"command": ...}`)
  - `core/agent/runner.py:339-344` (both normalizers applied, then `if command not in recognized: i = end; continue`)
  - `core/agent/runner.py:316-322` (`recognized` set omits context/tabs/apps/help/quit/exit)
  - `core/agent/runner.py:190-195` (leftover raw block recorded verbatim as a free-form "assistant" past action)
  - `sim_agent_service/simulator.py:479-480` (same `normalize_item` call)
  - `sim_agent_service/simulator.py:526-562` (context/tabs/apps branches execute fully)
  - `sim_agent_service/simulator.py:1049-1086` (help/quit/exit branches execute fully)
  - `agent.md:38-42` (Testing rule 3: simulator is the contract; drift is P0)

## Problem

`core/agent/command_input.py` is the shared normalizer created by #101 so "the accepted input set cannot drift again." Its `SHORTCUTS` table explicitly lists six observation/REPL keys that map to canonical commands:

```python
# core/agent/command_input.py:32-34,45-47
"list_apps": ("apps", None),
"list_tabs": ("tabs", None),
"context":   ("context", None),
"help":      ("help", None),
"quit":      ("quit", None),
"exit":      ("quit", None),
```

`normalize_item` rewrites `{"list_tabs": 1}` to `{"command": "tabs"}` on **both** paths (`runner.py:339-340`, `simulator.py:479-480`). But `AgentRunner`'s `recognized` set (`runner.py:316-322`) contains only config / note / diary / alarm / wait / execute / open / close. The normalized commands `context`, `tabs`, `apps`, `help`, `quit`, `exit` are therefore not in it:

```python
# core/agent/runner.py:342-344
if command not in recognized:
    i = end
    continue
```

The raw JSON block survives in `response` and `run()` records it verbatim as a free-form assistant past action (`runner.py:190-195`), re-rendered into `__past_actions__` on every later turn.

Observed side by side (same shortcut form, same agent):

```
{"list_tabs":1}  SIM: {"type":"result","command":"tabs",...} + compact past action + context refresh
                 RUN: block left in response -> {"role":"assistant","content":"{\"list_tabs\":1}"} past action
{"context":1}    SIM: full context observation + {"command":"context","compact":true} marker
                 RUN: raw {"context":1} leaked into __past_actions__, no state observed
{"list_apps":1}  SIM: full app catalog result + compact marker
                 RUN: raw {"list_apps":1} leaked into __past_actions__
{"help":1}       SIM: {"type":"help",...} + compact marker
                 RUN: raw {"help":1} leaked into __past_actions__
```

This is not already filed: #101 (done) added only `open`/`close` to `recognized` and did not cover these six keys; #239 is scoped to the in-turn **error-result** channel for genuinely unknown commands (e.g. `/wait`) and not to first-class sim commands; #247 covers only simulator past-action bloat for `apps`/`tabs`, not runner acceptance. The divergence is specifically that the **shared** normalizer advertises forms one path fully executes and the other silently leaks into durable history.

## Why it matters (vision link)

`agent.md:38-42` (Testing rule 3) is binding: `_dispatch` must accept exactly what `AgentRunner` accepts, and drift is a P0-class bug. `VISION.md:32` names "Drift: simulator vs production `AgentRunner` accepting different things" directly. `VISION.md:22-23` requires a human to be able to step into the agent's shoes via the simulator — rehearsing `list_tabs`/`context` there teaches a faithful observation, while the identical production input silently corrupts the rolling history. `VISION.md:24-25` adds a per-turn cost: the leaked raw block is re-rendered in `__past_actions__` on every subsequent rebuild.

## Suggested fix

Core/sim-local, one session. The core edit is unavoidable — the drift lives in `core/agent/runner.py` and `sim_agent_service/simulator.py`, not in an app dir (same reasoning as #101's builder notes). Pick one contract and apply it to both paths:

1. **Preferred (execute in production):** add `context`, `tabs`, `apps`, `help` (and `quit`/`exit` if they are to be real agent commands) to `recognized` at `runner.py:316-322`, with branches mirroring `simulator.py:526-562` and `:1049-1085` that consume the block and emit the same compact result/past-action shape. Put the shared result builders in `core/agent/command_input.py` so the two paths cannot re-diverge.
2. **Alternative (make them inert everywhere):** if these are simulator-REPL-only observation commands, remove the six keys from `SHORTCUTS` (`command_input.py:29-48`) and delete the corresponding sim branches (`simulator.py:526-562`, `:1049-1085`) plus their help-catalog entries (`:1053-1055`, `:1068-1069`), so both paths treat them identically as unrecognized.
3. Verify by observation, not assertions: drive `{"list_tabs":1}`, `{"context":1}`, `{"list_apps":1}` and `{"help":1}` through both `_dispatch` and `_handle_commands_in_order`; neither path may leave the raw block in `__past_actions__`, and the rebuilt contexts must be byte-identical. Run `tests/sim_observe.py` and read the full output.

## Builder notes

Took the preferred contract: execute the shared shortcut observation commands
in production too. `core/agent/runner.py` now lists `context`, `tabs`, `apps`,
`help`, `quit`, `exit` in `recognized` and has branches mirroring the simulator:
- `context` builds the same canonical context and exposes it in-turn while
  persisting only the compact `context_observation()` marker;
- `tabs` / `apps` emit the same data lists and persist `tabs_observation()` /
  `apps_observation()`;
- `help` renders `help_catalog()` and persists `help_observation(count)`;
- `quit`/`exit` consume the block with no durable state (production has no REPL
  to exit) so the raw shortcut can never become a past action.

All builders moved to `core/agent/command_input.py` and the simulator's
branches (including its inline help catalog) now call the same functions, so
the result/past-action shapes cannot re-diverge.

Evidence: `{"list_tabs":1}`, `{"context":1}`, `{"list_apps":1}`, `{"help":1}`
and `{"quit":1}` driven through `_handle_commands_in_order` now return an empty
response, surface the canonical observation in `visible_results`, and persist a
compact assistant row whose JSON key set matches the simulator's. No raw
shortcut block reaches `__past_actions__` on either path. The old
`test_core_shortcut_observation_commands_runner_drift_baseline.py` now asserts
the fixed result.

Regression test: `tests/test_core_shortcut_observation_commands_fix.py`
(5 shortcut cases; `pytest -q` 9 passed with the updated baseline).
Commit: `fix: 280 execute shared shortcut observation commands in runner`
(this commit; `git log --grep 'fix: 280'`).
