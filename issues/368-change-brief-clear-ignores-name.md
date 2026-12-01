# [P2] change_brief op=clear ignores `name` and wipes all named briefs

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit (relay node A)
- App/core paths: apps/change_brief/manifest.py:17, apps/change_brief/handler.py:403,409-412

## Problem
`manifest.py:17` documents `name` as "Brief name for assemble/list/clear", but
`execute_change_brief()` parses `name` at `handler.py:403` and then ignores it
for `clear`. `handler.py:409-412` is:

```python
if not error and op == "clear":
    empty = _empty_state()
    return _result("clear", "default", _empty_state(), {},
                   summary="change_brief: cleared", _state=empty)
```

It hardcodes `"default"` as the result name and returns `_empty_state()` with
`briefs: {}`, resetting the *entire* named-brief registry. Reproduced with the
real handler:

```
execute_change_brief({"op":"clear","name":"b1"}, {}, state_with_b1_and_b2)
  -> result["name"] == "default"
  -> result["_state"]["briefs"] == {}
```

An agent holding briefs `b1` and `b2` that calls `clear` on `b1` loses `b2` too,
and the returned name does not match the request, so it cannot tell what was
cleared. `op=list` likewise ignores `name` (`handler.py:414-430`), so the
manifest contract for two of the three ops is inaccurate.

## Why it matters (vision link)
VISION.md:5-6 says small local models drive the harness through brace-parsed
text and must be able to predict tool results from the contract; VISION.md:23
requires a human to be able to step into the agent's shoes via the simulator.
A documented `name` that is silently ignored breaks that contract and causes
silent data loss of other named briefs, invisible in the tab.

## Suggested fix
In `handler.py:409-412`, use the parsed `name`: when a `name` brief exists in
`state["briefs"]`, delete only that entry and preserve the rest; report that
same `name` in the result. If the intent is "clear everything" instead, change
the manifest `name` description to say it applies only to `assemble` and make
`clear` explicitly all-or-nothing — but then add an `op=list`-consistent way to
drop one brief. Add a test in `tests/test_apps_change_brief.py` asserting that
clearing one named brief leaves the others intact. App-shaped; no core change.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.
