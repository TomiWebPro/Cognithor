# [P1] Unrecognized `command` value: simulator emits a bounded `Unknown command` error + assistant past-action; production silently leaves the raw JSON block as free-form prose

- Status: done
- Area: drift
- Found: 2026-12-01 by cognithor-audit (issue-finder run)
- App/core paths:
  - `core/agent/runner.py:501-513` — production `recognized` frozenset (`config`, notes, diary, alarms, `execute`/`run`, `open`/`open_app`, `close`/`close_tab`, `context`, `tabs`, `apps`, `help`, `quit`/`exit`)
  - `core/agent/runner.py:529-553` — `command = normalize_command(str(cmd_obj.get("command","")).lower())`; `if command not in recognized: i = end; continue` (`:551-553`): the block is **not** consumed, no result is appended to `visible_results`, no past action is recorded here
  - `core/agent/runner.py:1040-1075` — `cleaned = "" if consumed_any else response` (`:1071`); leftover unknown-command JSON stays in `response`
  - `core/agent/runner.py:209-223` — `run()` then records `if response and response.strip() and not result_only: past_actions_svc.record_action(agent_id, "assistant", response, summary="response", ...)` (`:217-222`): the raw unknown-command block is persisted as a free-form `assistant` row on the production-only path; `result_only` cannot suppress it (`consumed_any` was not set)
  - `sim_agent_service/simulator.py:1092-1113` — `elif command in ("help",): ... elif command in ("quit","exit"): ... else: err = {"error": f"Unknown command: {command}", "type": "error"}; results.append(err); past_actions_svc.record_action(agent_id, "assistant", json.dumps(err), ...)` (`:1107-1113`)
  - `sim_agent_service/simulator.py:359-393` — embedded-prose path `_RECOGNIZED_EMBEDDED_COMMANDS` + `_extract_embedded_commands` silently *drops* unknown embedded blocks (no `Unknown command` there; that asymmetry is separate) — but for a **whole-input** JSON object the `else` branch fires
  - `core/agent/command_input.py:20-50,29-48` — `SHORTCUTS` / `COMMAND_ALIASES` / `normalize_command` applied identically on both paths; `help_catalog()` (`:429+`) advertises only the known command set; `error_result` (`:384-400`) is the shared bounded error builder both paths already reuse
  - `agent.md:27-42` (binding testing rule 3: `_dispatch` and `AgentRunner` must accept exactly the same things; drift = P0), `VISION.md:22-23,32`
  - `tests/test_core_parity_rejected_payload_smoke.py:14-20,225-245` — the repo's own smoke records this as known drift: "unknown slash-prefixed commands emit an error result plus a past action only there (the runner leaves the raw block in the response)"; `@pytest.mark.xfail(... strict=True)` `test_leading_slash_commands_same_in_turn_and_past_action_trace` (`:221-222`), with `SLASH` payloads `{"command":"/set_alarm",...}`, `{"command":"/open",...}`, `{"command":"/wait",...}` (`:34-38`)

## Problem

The agent.md contract makes `_dispatch` accept *exactly* what production `AgentRunner` accepts, and rejected commands are supposed to be observable identically on both paths. For an otherwise-valid JSON block whose `command` value is **not** a recognized command name (e.g. `{"command":"unknownxyz"}`, a slash-prefixed `{"command":"/wait","duration":1}`, or any model typo), the two dispatch paths diverge:

- **Simulator (`_dispatch`, whole-input):** computes `command`, falls to `else`, appends a bounded in-turn `{"type":"error","data":{"error":"Unknown command: <cmd>"}}`, records an `assistant` past action `{"error":"Unknown command: <cmd>","type":"error"}`, **does not** persist the raw block as free-form text, and trims. (The leading-slash case is exactly `Unknown command: /wait`.)
- **Production (`AgentRunner._handle_commands_in_order` + `run()`):** `if command not in recognized: i=end; continue` — no in-turn `command_results` entry, no `Unknown command` error, block not consumed; then `run()` records the raw block verbatim as a `summary="response"` `assistant` past action.

Observed side by side on this checkout (`tests.app_check.make_services`, fresh temp DB, identical raw input driven through `_dispatch` vs `_handle_commands_in_order` + the `run()` free-form recording step):

```text
input: {"command":"unknownxyz"}

SIM  results: [{"error": "Unknown command: unknownxyz", "type": "error"}]
SIM  past:    user {"command": "unknownxyz"}
              assistant {"error": "Unknown command: unknownxyz", "type": "error"}

RUN  visible (command_results): []                         # no in-turn error
RUN  leftover response: '{"command":"unknownxyz"}'          # not consumed
RUN  result_only: false
RUN  past (after run()'s free-form step): assistant '{"command":"unknownxyz"}'   summary="response"
```

Domain state is unchanged on both paths (nothing is executed); the divergence is purely the **observable rejection** and the **past-action trace**. Per agent.md rule 1 ("observe output, don't assert it"), a human rehearsing in `python -m cli_service.server -s` sees `Unknown command` while a production `AgentRunner.run()` turn silently re-persists the malformed block as assistant prose that re-enters every later rebuilt `__past_actions__` tab — exactly the per-turn waste VISION.md:24-25 forbids, and exactly the "accepted-input + observable-outcome" parity rule 3 forbids.

Sibling gaps already in this repo confirm the seam is real and currently *pinned as failing*, not closed: `tests/test_core_parity_rejected_payload_smoke.py` ships `strict=True` xfail on `test_leading_slash_commands_same_in_turn_and_past_action_trace` (`drift #110: simulator ... emits an unknown-command error + assistant past action; runner ... consumes neither`), and its module docstring says "Two known drifts are recorded as non-strict xfails and reported, not fixed." The repo's `COMMAND_ALIASES`/`normalize_command` deliberately keeps slash-prefixed names inert on both paths (`simulator.py:540-542`, "no simulator-only affordance"), but "inert" currently means *silently dropped + persisted as prose on runner* vs *bounded error + error row on simulator*.

## Why it matters (vision link)

- `agent.md:38-42` (binding testing rule 3): `_dispatch` must always accept exactly what production `AgentRunner` accepts, and both must produce matching observable outcomes; "Any drift breaks a human's ability to step into the agent's shoes — treat that as a P0 bug." A human rehearsing `{"command":"unknownxyz"}` sees an error; the real agent's identical output is silently persisted as free-form assistant text.
- `agent.md:29-33` ("Observe output, don't assert it... read the context/results with your own eyes"; "a human must always be able to step into the agent's shoes") + `VISION.md:22-23` (every app human-drivable through the simulator): the simulator surfaces a rejection production hides.
- `VISION.md:24-25` ("every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy."): production persists the raw unknown-command JSON into `__past_actions__`, re-rendered into every later rebuilt context; the simulator does not. A single model typo permanently adds a malformed row to the agent's own history on production but not in rehearsal.
- `VISION.md:32` names "Drift: simulator vs production `AgentRunner` accepting different things" as a first-class audit lens. `VISION.md:31-33` safe-by-default is not implicated; this is observable-outcome + history divergence.
- `agent.md:21` ("Tool calls are brace-parsed text... Keep command JSON exact — parsing is brittle") + `VISION.md:5-6` (ANY model incl. small local ones drives it): a small local model emitting an unrecognized `command` is the common case; production silently re-ingests its malformed block, and the agent cannot see (in-turn or in `__past_actions__`) that it was rejected.

## Suggested fix

Small, shared-contract, one session; no app-dir changes. agent.md says the shared `core/agent/command_input.py` exists "so the accepted input set cannot drift again." This finding does not require editing `core/` *logic* beyond making the runner reach parity; per COORDINATION.md hard rule 3 drift is filed via gate, and `core/` is frozen except for drift/parity fixes like this one.

1. Pick one contract (the simulator's is strictly better) and apply it on both paths for `command not in recognized`:
   - **Consume** the block (`response, i = self._drop_command_block(response, brace_pos, end); continue`, mirroring `_drop_command_block`, runner.py:430-443) so it can never re-enter `cleaned` / the `run()` free-form `summary="response"` step (`runner.py:217-222`, `cleaned` at `:1071`). Keep `result_only` semantics.
   - **Emit** `{"command":"error","data": error_result(f"Unknown command: {command}")}` in `visible_results` (shared `error_result`, `command_input.py:384-400`), matching simulator `{"type":"error","data":{"error":"Unknown command: <cmd>","type":"error"}}`. Reuse the runner's `_record_command_outcome` so an `assistant` error past action is written identically; simulator currently records `{"error":...,"type":"error"}` — unify the persisted spelling in one shared builder so both paths agree byte-for-byte.
2. Decide slash-prefixed names explicitly (they are already inert on both per `simulator.py:540-542` + `command_input.py` `normalize_command`, which does not strip `/`): treat `/wait`, `/open`, `/set_alarm`, etc. as unknown commands on both paths → same `Unknown command` + consumed + error row. Do **not** add slash aliasing on only one path.
3. Factor the recognized set to one `RECOGNIZED_COMMANDS` frozenset in `core/agent/command_input.py`, used by runner `recognized`, simulator whole-input `else`, and simulator `_RECOGNIZED_EMBEDDED_COMMANDS` (cross-reference open #579, which adds `context`/`tabs`/`apps`/`help`/`quit`/`exit` to the embedded set; this issue is the orthogonal `else`/`Unknown command` half and should not regress #579).
4. Keep command-less `{"foo":...}` input (`command == ""`, command-less `input` form, issue #317) and shortcut-key objects (`SHORTCUTS`, #101) **unaffected**: only a *present, non-empty, unrecognized* `command` string takes the new branch. Keep #509 consumed-block prose-drop, #243/#439 array handling, #336 unescape order, #277/#253 provenance decisions as-is.

## Verification (observe, don't assert — agent.md rule 1)

No wording snapshots; no deterministic wording assertions. Drive identical input through `python -m cli_service.server -s` and a full `AgentRunner.run()` turn with a stub LLM (`tests.app_check.make_services` + `_dispatch` vs `AgentRunner._handle_commands_in_order`, as `tests/test_core_parity_rejected_payload_smoke.py` does), then read in-turn results **and** both rebuilt `__past_actions__` tabs:

- `{"command":"unknownxyz"}` whole-input, and `{"command":"/wait","duration":1}` (slash-inert `SLASH` set), and `prose {...}`-embedded unknown: both paths now emit the same `Unknown command` error, consume the block, record the same `assistant` error row, persist no raw-block `summary="response"` row, mutate no domain state, rebuild context.
- Controls still identical: `{"command":"wait","duration":1}`, `{"command":"tabs"}`, `{"command":"help"}`, `{"command":"quit"}`, command-less `{"foo":1}` `input`, `SHORTCUTS` forms (`{"wait":...}`, `{"list_tabs":1}`, `{"open_app":"x"}`), JSON-array batch.
- Flip `tests/test_core_parity_rejected_payload_smoke.py::test_leading_slash_commands_same_in_turn_and_past_action_trace` from `strict=True` xfail to a real assertion; run `pytest -q tests/test_core_parity_*`, `tests/test_core_command_set_parity.py`, `python3 tests/sim_observe.py`, `pytest -q`. No parity/wording assertions weakened (agent.md rule 2).

## Non-duplication

Checked `ls issues/` (next free number 580) and `grep -l 'Status: open'`. No **open** issue covers unrecognized-`command` handling. Closest neighbors, disjoint:

- **#239 (done, P1, drift)** `runner-rejected-command-error-results-drift`: explicitly *names* this seam (`runner.py:... unrecognized commands leave the raw JSON block in response with no result/past action`; sim `...unknown`; its suggested fix #2 says "for unknown/unrecognized commands, choose one contract... preferably have the runner consume the block, emit the same compact error result and record the same assistant past action as simulator...; otherwise stop the simulator from persisting that error row. Do not leave the raw block in response on only one path."). **But it is marked `Status: done` while the code on this checkout does not implement it** (empirically `command_results=[]`, `leftover={"command":"unknownxyz"}`, raw-block `summary="response"` row; strict-xfail test at `tests/test_core_parity_rejected_payload_smoke.py:221-245` still pins the drift; module docstring says "reported, not fixed"). This issue re-opens exactly that orthogonal half as a currently-failing finding; it does not re-file anything from the already-applied #239 rejection branches (`config`, `set_alarm`, `wait`, `wait_until`, `execute` denial, `open`/`close`).
- **#579 (open, P1, drift)** `simulator-embedded-observation-commands-drift`: simulator `_RECOGNIZED_EMBEDDED_COMMANDS` omits `context`/`tabs`/`apps`/`help`/`quit`/`exit`. Different gap: there an *embedded* known command is dropped; here a *whole-input unknown* command diverges. Its own Non-duplication already separates `#480`/`#289`/`#277`/`#253`. Cross-ref; recommend one shared `RECOGNIZED_COMMANDS`.
- **#110 / #232 / #241 / #243 / #439 / #509 / #336 / #317 / #280 / #480** (referenced inside #239/#579): slash-inert `normalize_command`, whole-input unescape, no double-normalize, array residue, consumed-prose, escaped-embedded, command-less `input`, recognized observation commands, rejection-branch context refresh, alarm-banner consumption. Orthogonal to *unknown-name* handling; not re-filing.
- **#277 (open)** `simulator-user-role-command-past-actions-drift`: simulator records `user` rows for commands, production records none. Separate `user`-role question; this finding is about the `assistant` `Unknown command` error + raw-block `summary="response"` divergence. Composes with, not duplicates, #277.
- **#418 / #422** `execute`/`set_alarm` error command-label drift (done/open): in-turn `command` label for *rejected recognized* commands, not the `Unknown command` `else`. Not this.
- **#485 (open)** `uncoerced-command-fields-crash-both-dispatch-paths`: `execute app_id` non-string `AttributeError`, `tab_label` SQLite bind. Different field/type failure; `command` name itself is already `str(...)`-coerced at `runner.py:531`/`simulator.py:543`. Not this.
- **#457 (open)** `__note__` tab advertises nonexistent `list_notes`; **#539 (open)** `app_guide` advertises nonexistent simulator command. Advertised-command-not-recognized inside a tab/handoff; not runner-vs-simulator `Unknown command` dispatch. Not this.
- **#353 (open)** core-frozen policy conflict: noted; minimal parity fix proposed, no new capability.
- **#299 (open)** shared-`_lib` pipeline: unrelated `apps/_lib` leverage; this finding is drift, not a new shared helper. Not this.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.

(leave empty; builder fills in what it did + commit)
