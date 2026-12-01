# [P1] Simulator embedded-prose mode drops `context`/`tabs`/`apps`/`help` commands the runner executes (drift)

- Status: done
- Area: drift
- Found: 2026-12-01 by cognithor-audit (run #issue-finder-2026-12-01)
- App/core paths:
  - `sim_agent_service/simulator.py:359-368` — `_RECOGNIZED_EMBEDDED_COMMANDS` omits `context`, `tabs`, `apps`, `help`, `quit`, `exit`
  - `sim_agent_service/simulator.py:370-393` — `_extract_embedded_commands` applies `_normalize`/`normalize_command`, then keeps only `command in _RECOGNIZED_EMBEDDED_COMMANDS` (`:390`)
  - `sim_agent_service/simulator.py:493-510` — embedded fallback: on whole-input `json.loads` failure, `_extract_embedded_commands(raw)`; empty result -> `{"error": "Nothing matched with the available command", ...}` + context (`:498-508`)
  - `sim_agent_service/simulator.py:582-613`, `:1092-1106` — whole-input `context`/`tabs`/`apps`/`help` branches the embedded filter cannot reach
  - `core/agent/runner.py:501-513` — production `recognized` set includes `context`, `tabs`, `apps`, `help`, `quit`, `exit` (`:510`, comment cites issue #280)
  - `core/agent/runner.py:514-553` — production brace scan over free-form `response`; `if command not in recognized: ... continue` (`:551-553`); nothing requires whole-input-only
  - `core/agent/runner.py:998-1038` — runner `context`/`tabs`/`apps`/`help` (`:998-1033`) and `quit`/`exit` (`:1034-1038`) branches execute on the same embedded text
  - `core/agent/command_input.py:29-48` — shared `SHORTCUTS` table already maps `list_tabs`->`tabs`, `list_apps`->`apps`, `context`->`context`, `help`->`help`, `quit`->`quit`, `exit`->`quit`; `normalize_item`/`normalize_command` applied identically on both paths (`runner.py:529-531`, `simulator.py:388-389`, `:534-544`)
  - `core/agent/command_input.py:429-453` — `help_catalog()` advertises `context`, `tabs`, `apps`, `help`, `quit` to the model on both paths
  - `sim_agent_service/simulator.py:381-392` — own comment (issue #111): "model text that production executes yields 'Nothing matched' here and breaks the human-sim loop"
  - `agent.md:27-42` (testing rule 3: simulator is the contract; drift is P0), `VISION.md:22-23,32`

## Problem

agent.md rule 3 makes `_dispatch` accept *exactly* what production `AgentRunner` accepts. `core/agent/command_input.py` exists precisely so "the accepted input set cannot drift again." Both paths normalize identically and both scan ordinary prose for embedded `{...}` blocks. But the membership sets differ:

```python
# simulator.py:359-368  (embedded prose mode only; whole-input json.loads path is unaffected)
_RECOGNIZED_EMBEDDED_COMMANDS = {
    "config", "create_note", "edit_note", "reset_note_lifetime", "delete_note",
    "write_diary", "list_diary", "set_alarm", "acknowledge_alarm", "wait",
    "wait_until", "execute", "run", "open_app", "close_tab",
    "open", "close",
}
# ... no "context", "tabs", "apps", "help", "quit", "exit"
```

```python
# runner.py:501-513  (applied to every `{...}` block found in `response`, prose or not)
recognized = {
    "config", ..., "execute", "run", "open_app", "close_tab", "open", "close",
    # Issue #280: shared SHORTCUTS keys ... simulator already does this
    "context", "tabs", "apps", "help", "quit", "exit",
}
```

Consequences, verified by driving both entry points with identical input on this checkout (`_dispatch` vs `AgentRunner._handle_commands_in_order`, full `make_services` stack):

```text
input: Sure thing! {"command":"tabs"} hope that helps     (prose + embedded block)

SIM results:   [{'type': 'context', ...}]                 # `tabs` NOT executed; "Nothing matched" recorded internally
               past action assistant: {"error": "Nothing matched with the available command", ...}
RUN visible:   [{'command': 'tabs', 'data': [...]}]       # `tabs` executed; block consumed; prose discarded (#509)
```

Differential matrix on the same harness (1 = command executed / consumed):

```text
form                         mode       sim run
{"command":"context"}        embedded   0   1   <== DRIFT   (whole-input `context` is 1/1 on both)
{"command":"tabs"}           embedded   0   1   <== DRIFT   (whole-input `tabs` is 1/1 on both)
{"command":"apps"}           embedded   0   1   <== DRIFT   (whole-input `apps` is 1/1 on both)
{"command":"help"}           embedded   0   1   <== DRIFT   (whole-input `help` is 1/1 on both)
{"list_tabs":1}              embedded   0   1   <== DRIFT   (whole-input `list_tabs` is 1/1 on both; SHORTCUTS->tabs then filtered)
{"list_apps":1}              embedded   0   1   <== DRIFT   (whole-input `list_apps` is 1/1 on both; SHORTCUTS->apps then filtered)
{"command":"quit"}/{"command":"exit"}/{"quit":1}/{"exit":1}
                             embedded   0   0   (see note; whole-input sim emits `{"type":"quit"}`, runner consumes silently)
{"command":"wait",...}       embedded   1   1   (control; no drift)
{"command":"create_note",...} embedded  1   1   (control; no drift)
```

"executed/consumed" in my checker: simulator needs a `command`/`type=="quit"`/`type=="help"` result matching the canonical command; runner needs a `command_results` entry. `quit`/`exit` runner emits nothing in `command_results` by design (#280: production has no session to exit) — my checker counts that as 0 on both sides in embedded mode, see note.

The `quit`/`exit` note: `_RECOGNIZED_EMBEDDED_COMMANDS` also lacks `quit`/`exit`, so in embedded-prose mode the simulator rejects (`"Nothing matched"` + records a `user` row + `assistant` error row) a `quit` block that the runner silently consumes (no durable state); whole-input `{"command":"quit"}` on the simulator emits `{"type":"quit"}`. #280 already decided production has no REPL and consumes `quit`/`exit` without durable state — but it did not require embedded-mode parity for *acceptance*, and the simulator-embedded rejection adds a `"Nothing matched"` + history rows the runner never writes. This is a smaller slice of the same root cause; the primary finding is `context`/`tabs`/`apps`/`help` (+ `list_tabs`/`list_apps`).

The asymmetry exists only in embedded mode. `json.loads(clean)`-parseable whole input goes straight to the `command in (...)` branches on both paths; a model that wraps `{"command":"tabs"}` in ordinary prose (the documented brace-parsed style; `agent.md:21`, `VISION.md:5-6`, small local models) hits `_extract_embedded_commands`, whose narrower set silently drops exactly the observation commands issue #280 added to production and whose own comment promises it mirrors the runner's recognized set.

## Why it matters (vision link)

- `agent.md:38-42` (binding testing rule 3): "`sim_agent_service/simulator.py` `_dispatch` must always accept exactly what production `AgentRunner` accepts, and both must funnel through `AppTabManager.process_tab_operations`. Any drift breaks a human's ability to step into the agent's shoes — treat that as a P0 bug." A human rehearsing `context`/`tabs`/`apps`/`help` wrapped in prose sees `Nothing matched` while the real agent's identical output executes.
- `VISION.md:22-23` — every app human-drivable through the simulator; a human must always be able to step into the agent's shoes. Simulator silently rejecting observation commands defeats faithful rehearsal.
- `VISION.md:32` — names "Drift: simulator vs production `AgentRunner` accepting different things" as a first-class audit lens. `VISION.md:31-33` ("Safe by default... confirmations honored") is unaffected; this is purely accepted-input divergence.
- `VISION.md:24-25` ("every wasted token in `generate_interface()` is paid on EVERY turn") — the simulator path additionally writes a spurious `assistant` `"Nothing matched"` error row plus a `user` row into `__past_actions__`, re-rendered into every later rebuilt context, for input production never persists; and humans can't observe in-simulator what production would render. (Past-action divergence itself is tracked separately; here it is a symptom of the rejected acceptance.)
- `agent.md:5-6` ("Tool calls are brace-parsed text... Works with any provider incl. local models without tool-use APIs. Keep command JSON exact — parsing is brittle.") — precisely why both paths run the same tolerant scanner; a narrower recognized set on one path re-introduces the brittleness the shared `command_input` module was built to remove.

## Suggested fix

Small, simulator-only, one session; keep `AgentRunner` unchanged. **Not a core change required** beyond the shared module that is already the single source of truth.

1. Add `"context"`, `"tabs"`, `"apps"`, `"help"`, `"quit"`, `"exit"` to `_RECOGNIZED_EMBEDDED_COMMANDS` (`simulator.py:359-368`). `list_tabs`/`list_apps` need no entry: `_normalize`/`normalize_command` already rewrite them to `tabs`/`apps` before the membership test at `:390`, exactly as production does.
2. Keep the existing `quit`/`exit` decision from #280 (simulator emits `{"type":"quit"}`; production has no session and consumes silently with no durable state); adding the names to the embedded set just makes acceptance match production. Do not introduce production-side `quit` handling.
3. Prefer preventing re-drift (leverage, `VISION.md:34`): define one `RECOGNIZED_COMMANDS` frozenset in `core/agent/command_input.py` (the module whose docstring already promises "the accepted input set cannot drift again"), have production `recognized` and simulator `_RECOGNIZED_EMBEDDED_COMMANDS` both reference it, and have `_extract_embedded_commands` reuse the same membership test. If the repo's "core is frozen" rule prevents editing `core/`, the one-line-per-name addition in `simulator.py` alone closes the observed gap; note the shared-set follow-up for the gate.
4. Do not regress the already-closed neighbors: #280 (runner recognizes these; shared `SHORTCUTS`), #111 (embedded shared normalizers applied before the membership test), #117 (`open`/`close` canonical + alias in embedded set), #241 (no second `normalize_item` pass in embedded mode), #509 (consumed block drops surrounding prose on both paths), #243/#439 (array residue / non-object elements), #336 (whole-input unescape before embedded extraction; embedded currently uses `raw`, tracked separately — do not fix here), #317 (command-less `input` form), #480 (rejection branches still refresh context), #289 (alarm banner on no-context branches).

## Verification (observe, don't assert — agent.md rule 1)

No wording snapshots. Per `agent.md`, drive identical text through `python -m cli_service.server -s` and through a full `AgentRunner.run()` turn with a stub LLM, then read both rebuilt `__past_actions__` tabs and in-turn results. My checks above use the repo's own `tests/app_check.py::make_services` + `_dispatch` vs `AgentRunner._handle_commands_in_order`, the same harness shape `tests/sim_observe.py` replays.

- Same `Sure thing! {"command":"X"} hope that helps` for `X in {context, tabs, apps, help}` plus `{"list_tabs":1}` / `{"list_apps":1}` embedded forms: simulator now emits the same observation payload and persists the same compact marker (`context_observation`, `tabs_observation`, `apps_observation`, `help_observation`, `help_catalog` from `core.agent.command_input`) as production; `__past_actions__` row sets match; no `"Nothing matched"` row appears; prose around the block is dropped on both (#509).
- Control: `{"command":"wait","duration":1}` embedded in prose still executes identically on both (it already does); whole-input `{"command":"X"}` unaffected.
- Run `python3 tests/sim_observe.py`, `pytest -q tests/test_core_command_set_parity.py`, `pytest -q tests/test_core_parity_*`, and `pytest -q` — no existing parity/wording assertions weakened (per agent.md rule 2; only `_RECOGNIZED_EMBEDDED_COMMANDS` membership changes).

## Non-duplication

- **#280** (done): runner `recognized` *omitted* `context`/`tabs`/`apps`/`help`/`quit`/`exit`; fixed on the **production** side and added `SHORTCUTS` normalization. This finding is the inverse remainder: production now recognizes them, but the **simulator's embedded-prose** membership set (`_RECOGNIZED_EMBEDDED_COMMANDS`) still omits exactly those names; #280's fix leaves that claim on #117's own note ("mirrors the runner's `recognized` set") inaccurate without closing the embedded path.
- **#111** (done): embedded extractor must apply shared `_normalize`/`normalize_command` *before* the membership test. It is applied; the test target set is still narrower. `list_tabs`/`list_apps` normalize to `tabs`/`apps`, which are then filtered out.
- **#117** (done): added `open`/`close` canonical + `open_app`/`close_tab` aliases to `_RECOGNIZED_EMBEDDED_COMMANDS`. Scoped to `open`/`close`, not the observation/REPL commands; its `:117-119` note that the set "mirrors the runner's `recognized` set" is not true today.
- **#241** (done): no double `_normalize` in embedded mode. Orthogonal.
- **#243** (open): JSON-array `[,]` wrapper residue on the **runner**; not about recognized-set membership in the simulator's embedded filter. **#439** (open): non-object array element drift. Distinct.
- **#509** (done): prose around a consumed block is dropped; past-action parity for embedded turns. Independent of whether `context`/`tabs`/`apps`/`help` are *recognized* in embedded mode. **#336** (open): backslash-escaped quotes in embedded prose (simulator passes `raw`, not `clean`, to `_extract_embedded_commands`); disjoint. **#480** (open): simulator rejection branches skip context refresh; **#289** (open): due-alarm banner consumed on no-`_ctx()` branches; **#420/#464** etc. — different invariants.
- **#247** (open): simulator `apps` observation persists the full catalog; **#248** (open): stale alarm banner; **#277** (open): user-role vs assistant-role command past actions; **#253** (open): `open` provenance. These assume `apps`/`tabs`/`context` *execute* in the simulator; they are not about embedded-mode acceptance. **#457** (open): `__note__` tab advertises a nonexistent `list_notes` command; unrelated. **#539** (open): `app_guide` advertises a nonexistent simulator command; unrelated to this recognized-set drift.
- **#317** (done): command-less `input` form; `"input"` is in neither set and handled separately. **#126/#192/#207/#211/#485** (input-robustness, done/open) concern coercion, not membership. No open issue names `_RECOGNIZED_EMBEDDED_COMMANDS` missing `context`/`tabs`/`apps`/`help`; `grep -ri embedded` + `grep -ri 'Nothing matched' issues/` show only #336/#480/#484-class neighbors.
- Not **#353** (open): "core frozen policy conflict"; this finding itself notes the simulator-only minimal fix and optional shared-set follow-up, and hard rule per COORDINATION.md is that drift is filed via gate, not silently core-edited.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.

