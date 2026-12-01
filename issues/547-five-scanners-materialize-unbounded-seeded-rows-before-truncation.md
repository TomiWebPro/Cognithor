# [P1] Five scanner renderers materialize unbounded model-seeded row lists before truncating them

- Status: done
- Area: waste
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/api_diff/handler.py:656-660` — `rows = [... for f in res.get("findings", [])]` with no `[:N]`; `:662-664` — `"\n".join(rows)` then `truncate_lines` discards almost all of it
  - `apps/change_impact/handler.py:637-646` — three uncapped loops over `res["refs"]`, `res["importers"]`, `res["tests"]` all appended to `rows`; `:648-650` — join then truncate
  - `apps/test_coverage_map/handler.py:548-560` — three uncapped comprehensions over `res["untested"]`, `res["covered"]`, `res["orphan_tests"]`; `:562-564` — join then truncate
  - `apps/repo_map/handler.py:715`, `:727`, `:733` — uncapped loops over `res["modules"]`, `res["entry_points"]`, `res["skipped"]`; `:741-742` — join then truncate (only `defs[:3]`, `dirs[:4]`, `layers[:4]` are capped)
  - `apps/call_site_audit/handler.py:421` — uncapped loop over `res["findings"]`; `:430-432` — join then truncate
  - Capped siblings for contrast: `apps/context_audit/handler.py:376` — `for row in r.get("rows", [])[:20]`; `apps/handoff_card/handler.py:298` — `res.get("cards", [])[:12]`
  - `core/agent/command_input.py:249-270` — `strip_reserved_action_keys()` strips only harness-owned keys, so a model can seed an arbitrarily long `result` list in `open_app` params
  - `core/app/app_manager.py:1136,1144` — every tab re-rendered on each context build (twice per production turn, `core/agent/runner.py:139,224`)

## Problem

These five `success_lines()` renderers build a full list of f-strings from a
model-seedable `result` list, join it into one multi-megabyte string, and only
*then* cap the rendered output:

```python
# apps/api_diff/handler.py:656-664 (representative)
rows = [
    f"{f.get('change', '')}: {f.get('name', '')} "
    f"({f.get('risk', '')}, {f.get('detail', '')})"
    for f in res.get("findings", [])        # <-- no [:N]; res = params["result"], model-seedable
]
if rows:
    preview, pre_trunc, _, _ = truncate_lines(
        "\n".join(rows), max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS)
```

`change_impact:637-646`, `test_coverage_map:548-560`, `repo_map:715-742` and
`call_site_audit:421-432` do the same over `refs`/`importers`/`tests`,
`untested`/`covered`/`orphan_tests`, `modules`/`entry_points`/`skipped`, and
`findings`. Sibling renderers already cap the list *before* building rows
(`context_audit:376` `[:20]`, `handoff_card:298` `[:12]`); these five do not.

The rendered token count is bounded, so this is not the single-giant-line
family (#533/#544) and not a request echo (#295/#470/#496/#500). The cost is
per-turn CPU and allocation: a model can open a tab with
`{"result":{"success":true,"findings":[…100k entries…]}}` (reserved-key
stripping bounds keys, not list length), and every context build allocates
100k intermediate strings plus one multi-megabyte joined string before the
10k-char cap throws it away. Production rebuilds twice per turn, so a single
tab can impose tens of MB of throwaway work per turn for the life of the tab —
a cheap, repeatable slow-down the human observer cannot see in the rendered
context, which looks identical to an honest capped listing.

Distinct from filed issues: `issues/295`/`issues/470`/`issues/496` bound the
*request-field echo* (`func`, `paths`, `target` strings), not the `result` row
list; `issues/533`/`issues/544` bound a *single seeded field's width*, not the
number of rows iterated; `issues/302` bounds the *persisted dataset*, not the
per-build materialization; `issues/528`/`issues/531` are in core, not these
handler renderers. None caps the row count before `join`.

## Why it matters (vision link)

`VISION.md:24-25` — "context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid on EVERY turn. Bloat is the enemy"; `VISION.md:27`
— "Lean and fast"; `VISION.md:33` names "untruncated listings" as the waste
lens. An unbounded listing materialized on every rebuild is exactly that
cost, even after the final token cap. `VISION.md:22-23` requires a human to
observe the tab via the simulator, but the waste is invisible there. The fix
is app-local `[:N]` caps on each list, honoring VISION.md:12-15
extension-only growth — no frozen-core or `apps/_lib/` edit is needed.

## Suggested fix

App-local only; one builder session can cover all five handlers:

1. Before building `rows`, apply a `[:N]` cap (match the
   `_INTERFACE_LINES`/sibling precedent, e.g. `[:20]` or `[:50]`) to each
   seeded list:
   `res.get("findings", [])`, `res["refs"]`/`res["importers"]`/`res["tests"]`,
   `res["untested"]`/`res["covered"]`/`res["orphan_tests"]`,
   `res["modules"]`/`res["entry_points"]`/`res["skipped"]`, and
   `res["findings"]` in `call_site_audit`. Keep the existing `[:3]`/`[:4]`
   inner caps in `repo_map` unchanged.
2. Keep the final `truncate_lines` calls and the stored full values in tab
   params — bound only the per-build materialization, not the result/execute
   payload (per `issues/274-*`).
3. Do not change `config_schema`, mode validation, or result-row caps —
   those are separate filed concerns (#401, #441, #369, etc.).
4. Verify by observation, not assertion (agent.md testing rules): in
   `python -m cli_service.server -s`, open each of the five tabs with a
   100k-row seeded `result`, READ the rebuilt context and confirm the same
   capped listing appears promptly and that normal short results render
   byte-for-byte as before. Run `python3 tests/sim_observe.py` and read the
   full output. No `core/` change.

## Builder notes
Verified on main 2026-12-02: fix present + targeted smokes green.
