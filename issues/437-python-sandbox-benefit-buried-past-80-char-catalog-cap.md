# [P2] `python_sandbox` catalog line never shows its benefit — 468-char description buries the useful clause at char 394

- Status: done
- Area: leverage
- Found: 2026-11-27 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/python_sandbox/manifest.py:4-8` — 468-char description; the only
    clause stating what the app is *for* starts at char 394
  - `core/app/list_apps.py:12,35-48` — catalog truncates each description to
    80 chars, so the benefit clause is never rendered
  - `audits/apps/_metrics.json` — `python_sandbox.desc_chars = 468`; catalog
    uses an 80-char description budget

## Problem

The 80-char catalog line for this app is:

```
python_sandbox | Python Sandbox | Execute short Python snippets in a restricted child interpreter. No open(), no o...
```

That is 80 chars of *restrictions*. The differentiating sentence —
`Useful for deterministic calculations the agent can observe through a tab.` —
starts at **char 394** of the 468-char description, and `Use print(...) for
output` at char 323; neither can ever appear in the catalog. The visible text
does not contain "calculat", "compute", "exact" or "result".

The catalog is the app-selection surface rendered every turn, so a small model
looking for a way to get an exact value has no positive signal that this app is
the dedicated calculator. It falls back to `terminal` (`python3 -c ...`), a
full shell that inherits the host environment (#431) and has no per-call
stdout/CPU/output contract. This is a selection-signal defect, not prose
polish: same 80-char budget, different content, different tool chosen.

## Why it matters (vision link)

VISION.md:16-17 — a human/agent must be able to see and choose the right app;
VISION.md:24-25 — "context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid on EVERY turn", so the catalog line is the
cheapest place to spend a signal. VISION.md:12-15 — the fix is extension-only
(one manifest string), no core edit. The audit README explicitly lists "its
manifest description is a poor selection signal in the 80-char catalog" as a
defect class this review exists to catch.

## Suggested fix

App-local, one session, zero core edit and zero token cost:

1. Reorder `manifest.py:4-8` so the first 80 chars carry the benefit, e.g.
   `Run short Python snippets for exact, deterministic calculations with
   capped, tab-visible stdout. Use print(...). Confirm required. Sandbox blocks
   ...` — move the long no-open/no-os/no-dunder disclaimer to the end.
2. Keep the full 468-char text available for `execute list_apps` / detail views;
   do not shorten the safety documentation, only reorder it.
3. Verify by reading the rebuilt catalog in the simulator (`python -m
   cli_service.server -s`, then READ context): the first 80 chars must name the
   calculation use case, and `python3 tests/sim_observe.py` must still pass.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

