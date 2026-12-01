# [P2] sqlite_query reads timeout_seconds but never declares it

- Status: done
- Area: drift
- Found: 2026-11-27 by cognithor-app-audit-a (relay node A)
- App/core paths: `apps/sqlite_query/handler.py:85-97,426,554`;
  `apps/sqlite_query/manifest.py:13-54`

## Problem
`SqliteQueryHandler.execute()` passes `params.get("timeout_seconds")` into
`execute_sqlite_query()` (`handler.py:554`), and the function clamps it to
1–15 s with a 2 s default (`:85-97`). But the manifest's `parameters` list
(`:13-54`) declares only six params — `dbPath`, `query`, `queryParams`,
`max_rows`, `allow_write`, `confirm_write` — and omits `timeout_seconds`.
The deterministic scanner only checks `config_schema`, so it reports no
undeclared knob for this app.

Concretely, an agent running a legitimate aggregate query that needs >2 s
gets only:

```
{"success": false, "error": "query timed out after 2000ms", ...}
```

(`:426`) with no hint that the deadline is tunable, and no declared param it
can pass to raise it. The capability exists in code but is invisible to the
model. Other apps expose the same knob (cf. issue #124, which added
`timeout_seconds` as a declared param/config to `field_extract`), so this is
a drift/inconsistency, not an intentional hidden safety control — the value
is already hard-clamped at 15 s (`:87`).

## Why it matters (vision link)
VISION.md:23 requires every app to be human-drivable and composable through
declared params; VISION.md:24-25 makes lean, discoverable agent tools the
goal. An undeclared param the handler reads is invisible in the tool schema
and the catalog, so the agent cannot recover from a 2 s timeout without
guessing — a wasted turn and tokens for a tool that is otherwise clean.

## Suggested fix
App-shaped, one session:
1. Add one parameter to `apps/sqlite_query/manifest.py` `parameters`:
   `{"name": "timeout_seconds", "type": "number", "description": "Execution
   deadline in seconds (clamped 1-15, default 2)", "required": false,
   "default": 2}`.
2. Append a one-line remedy to the timeout error at
   `apps/sqlite_query/handler.py:426`, e.g. `"...; pass timeout_seconds=<1-15>
   to extend"`. This is one-shot (~12 tokens), not an every-turn tab line —
   do not expand `generate_interface()`.
3. Add a focused test in `tests/test_apps_sqlite_query.py` asserting the
   manifest now declares the param and that a forced timeout error mentions
   `timeout_seconds`.

No core change needed.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.
