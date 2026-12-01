# [P2] research_loop reads five params the manifest does not declare

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-audit (relay node B)
- App/core paths: apps/research_loop/manifest.py:15-42,71-78;
  apps/research_loop/handler.py:322-323,383,462,727-731

## Problem
`manifest.py` declares 12 parameters and 3 config settings, but the handler
reads five inputs that appear in neither:

- `p.get("context", "")` — handler.py:322, feeds `_cue_rows` ambiguity scoping.
- `p.get("assumed_scope")` — handler.py:323, marks scope fields already assumed
  so their ambiguity cues are suppressed (`_SCOPE_FIELDS`, :33).
- `p.get("queries_json")` — handler.py:383, adds caller-supplied queries to the
  plan ledger.
- `p.get("visited_json")` — handler.py:462, seeds the fetch visited/dedupe set.
- `p.get("max_chars", config.get(...))` — handler.py:730 (`_caps` lambda :728),
  a cap read from both params and config but declared in neither schema.

Manifest `opts_json` (:40-41) claims "caps" are among its knobs, but `_caps`
(:727-731) reads `p`/`config` only and never consults `_opts` (:129-133), so
that promise is dead. The dossier's `config_undeclared: []` is a false negative:
the AST heuristic misses `config.get(k, d)` behind the `g` lambda.

Consequence: an agent that discovers the app from its manifest cannot pass
`context`, `assumed_scope`, `queries_json` or `visited_json`, so four designed
capabilities are unreachable through normal use; an admin cannot tune
`max_chars`. There is no test exercising any of these paths
(`tests/test_apps_research_loop.py:37-91` only covers a plain intake execute).

## Why it matters (vision link)
VISION.md:5-6 promises any model can drive an app through brace-parsed text;
VISION.md:12-15 defines new capability as `manifest.py + handler.py`. A param
that exists only in the handler breaks that contract — the manifest half of
the capability is missing, so the app's own discovery surface advertises less
than it can do. VISION.md:24-25 also makes every wasted token expensive: an
agent forced to guess an undeclared param spends turns probing.

## Suggested fix
App-shaped, one session: in `apps/research_loop/manifest.py`, add `context`,
`assumed_scope`, `queries_json` and `visited_json` to `parameters` (with the
same defaults as the handler: `""`, `""`, `"[]"`, `"[]"`), and add `max_chars`
to both `parameters` and `config_schema` (default 240, 1-1000, matching
`:730`). Either correct the `opts_json` description to drop "caps" or make
`_caps` actually read caps from `_opts` — pick one, do not leave both. Add one
intake test passing `context` + `assumed_scope` and one plan test passing
`queries_json` so the declared params are proven live. No `core/` edit.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.
