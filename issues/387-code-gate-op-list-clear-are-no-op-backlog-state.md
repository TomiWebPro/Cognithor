# [P2] code_gate op=list/op=clear advertise backlog state but are no-ops

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit-a (code_gate review)
- App/core paths: `apps/code_gate/manifest.py:18-20`,
  `apps/code_gate/handler.py:20`, `:796-808`, `:828-835`

## Problem
`manifest.py:18-20` declares `op` with enum `run|list|clear` and the description
"run executes the lens; list/clear manage triage backlog state." Neither op
manages any state:

- `handler.py:799` — `op == "clear"` returns `_cleared(mode)`, which is just
  `_fail()` with `success=True` flipped on (`:96-98`): a fresh empty result.
- `handler.py:805-808` — `op == "list"` returns the same `_cleared(mode)` with
  `op="list"` and a hardcoded `state=empty` summary.
- Neither branch reads or writes a backlog. The scanner confirms
  `result state keys: none`, `module state: none`, `app_store: false`
  (`audits/apps/_dossiers/code_gate.md:72-74`).

Measured on this revision:
`execute_code_gate({"mode":"triage","op":"list"}, {})` →
`success=True, finding_count=0, backlog=[], past_action_summary="code_gate
triage: op=list state=empty"`, even immediately after a successful triage run
that produced a ranked backlog. The backlog only ever lives in the caller's
`findings_json` for the duration of one call.

An agent that follows the manifest and calls `op=list` on the next turn to recall
the backlog it just built gets an empty list, then has to re-paste the entire
`findings_json` blob to re-rank. That is a false capability in the 80-char catalog
and a wasted turn for a small model.

## Why it matters (vision link)
`VISION.md:3` defines Cognithor as a "tab-state agent harness" and `:19-21` calls
for apps composed into multi-step coding loops; `audits/README.md:13-14` names
"holds state the agent must re-paste every turn" as a core anti-pattern. A
fix-loop gate whose backlog cannot be listed or cleared between turns breaks that
promise. Drift lens (`VISION.md:32`): the manifest advertises behaviour the
handler does not implement.

## Suggested fix
App-shaped, no core change, in one session:

1. Implement both ops against the tab-authoritative backlog the handler already
   echoes in `execute()` (`:828-835`): on `op=list`, read the stored result's
   `backlog` from the incoming tab params and return it with `op="list"`; on
   `op=clear`, return the empty result *and* clear the stored tab state so the
   next triage starts fresh.
2. If the stateless design is intentional instead, delete `list`/`clear` from
   the `op` enum (`:20`, `:797-808`) and rewrite the `op` description in
   `manifest.py:18-20` to "run executes the lens". Do not leave dead enum values
   a small model can call.
3. Add one smoke in `tests/test_apps_code_gate.py` asserting that `op=list`
   after a triage run returns the same `finding_count` as that run (option 1),
   or that `op=list|clear` return `unknown op` (option 2).

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.
(leave empty; builder fills in what it did + commit)
