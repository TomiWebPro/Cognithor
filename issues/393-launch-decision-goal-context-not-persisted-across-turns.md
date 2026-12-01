# [P2] launch_decision drops goal_json.context from tab state, flipping done criteria to unknown on the next turn

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit-a (launch_decision review)
- App/core paths:
  - `apps/launch_decision/handler.py:210-218` (`_seed_state` keeps only goals/current/observations)
  - `apps/launch_decision/handler.py:374,383` (`context` is a local parsed from `goal_json.context`, never stored)
  - `apps/launch_decision/handler.py:411` (bare-field criteria are evaluated against that local `context`)
  - `apps/launch_decision/handler.py:221-222,357,368,442` (`_state_str` / `state_json` is the only transplant payload)
  - `apps/launch_decision/handler.py:796-799,814-822` (caller state wins, else labeled-tab state is authoritative)
  - `tests/test_apps_launch_decision.py:20-24,43-70` (the only context-based criterion test covers turn 1 only)

## Problem
`outcome` mode supports criteria with a bare `field`, which are evaluated
against `goal_json.context` (`:411`). That context is parsed into a local
variable on every call (`:374,383`) but is never added to `state`, so it is not
in the `state_json` written to the tab (`:821`) or returned to a tab-less
caller (`:442`). On the next turn, with no `goal_json`, those criteria have
nothing to evaluate against and silently become `unknown`.

Measured on this revision with the real handler (`cl100k_base`, isolated state):

```python
G = {"text":"T","criteria":[{"id":"c1","check":{"field":"ready","op":"eq","value":True}}],
     "context":{"ready":True}}
a = h.execute({"mode":"outcome","goal_json":json.dumps(G)})
b = h.execute({"mode":"outcome","state_json":a["state_json"]})
# a: done=True,  score="1/1", rows[0].status="met"
# b: done=False, score="0/1", rows[0].status="unknown"
```

Re-passing the same context restores `done=True, score="1/1"`. So the agent
must re-paste the context on every turn — exactly the anti-pattern the tab
state exists to avoid — and a small model that does not will get a false
`INCOMPLETE` verdict plus a spurious `next_hint` telling it to replan a goal
that is already met. The shipped smoke test uses precisely this bare-field
shape (`tests/test_apps_launch_decision.py:22-23`) but never calls execute a
second time, so the regression is invisible.

## Why it matters (vision link)
`VISION.md:3-4` / `agent.md:21`: "State is tabs, not transcript";
`audits/README.md:13-14` names "holds state the agent must re-paste every turn"
and hides state the agent needs ("wrong turns") as core anti-patterns. A
pre-launch gate whose `done` flag flips to false when the agent simply asks
again breaks the composed-run decision loop: downstream `replan`/`resume`
handoffs fire on a goal that was already satisfied.

## Suggested fix
App-shaped, no core or manifest change, one session:

1. In `_seed_state` (`:210-218`), include `context` in the returned state
   (`_clean_str`-capped dict from the parsed seed), so an incoming
   `state_json` can transplant it too.
2. In `_outcome` (`:374`), initialize `context = state.get("context", {})`;
   after parsing `goal_json.context` at `:383`, assign it to
   `state["context"]` so `_state_str` (`:442`) and the tab write (`:821`)
   persist it.
3. Add one test to `tests/test_apps_launch_decision.py`: after the existing
   first execute, call execute again with only the returned `state_json` and
   assert `done is True` and `score == "1/1"`.

Measured cost of the fix: state string grows 86→111 chars (+6 tok) for a
typical one-key context, one-shot per execute; the always-rendered tab is
unchanged (0 tok per turn). Do not echo the context into `rows`/`past_action_summary`.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.
(leave empty; builder fills in what it did + commit)
