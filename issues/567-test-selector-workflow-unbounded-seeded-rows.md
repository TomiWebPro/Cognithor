# [P2] `test_selector` and `workflow` materialize unbounded model-seeded row lists before truncating them

- Status: done
- Area: waste
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/test_selector/handler.py:365` — `result = params.get("result") or params.get("last_result")` (model-seedable); `:380-385` — two uncapped comprehensions over `res["tests"]` / `res["unmapped_sources"]`, joined at `:390` then capped by `truncate_lines` at `:389-392` (`_INTERFACE_LINES=50`, `_INTERFACE_CHARS=4000`)
  - `apps/workflow/handler.py:250-251` — same model-seedable `result`; `:272-278` — uncapped loops over `res["steps"]` / `res["rejected"]` with no `[:N]`; `:294` — final `truncate_lines(..., max_chars=10000)` is the only bound
  - `core/agent/command_input.py:249-270` — `RESERVED_ACTION_KEYS` strips only `agent_id`, `_tab_label`, `_app_config` and underscore-prefixed keys, so a model can seed an arbitrarily long `result` list through `open_app` params
  - `core/app/app_manager.py:1136,1144` — every tab is re-rendered on each context build (twice per production turn, `core/agent/runner.py:139,224`)
  - Capped siblings for contrast: `apps/context_audit/handler.py:376` (`for row in r.get("rows", [])[:20]`), `apps/handoff_card/handler.py:298` (`res.get("cards", [])[:12]`)
  - Distinct from open #547 (`issues/547-five-scanners-materialize-unbounded-seeded-rows-before-truncation.md`) — it names `api_diff`, `change_impact`, `test_coverage_map`, `repo_map`, `call_site_audit`, not these two; #470 names `test_selector:367-372` (request echo, not the `result` row loop); #446 names `workflow:266-284` but targets duplicate `Recipe`/`Stages` rendering, not unbounded materialization; #245 is a shared row-preview helper request, not a row-count cap.

## Problem

Both renderers build a full list of strings from a model-seedable `result`
list, join it into one large string, and only *then* cap the output:

```python
# apps/test_selector/handler.py:380-392
row_lines = [
    f"{r.get('path', '')} <- {','.join(r.get('sources', [])) or '-'} "
    f"[{','.join(r.get('reasons', []))}]"
    for r in res.get("tests", [])          # <-- no [:N]; res = params["result"], model-seedable
]
row_lines += ["unmapped: " + p for p in res.get("unmapped_sources", [])]  # <-- no [:N]
if row_lines:
    preview, pre_trunc, _, _ = truncate_lines(
        "\n".join(row_lines), max_lines=_INTERFACE_LINES,
        max_chars=_INTERFACE_CHARS,
    )
```

```python
# apps/workflow/handler.py:272-278
for step in res.get("steps", []):          # <-- no [:N]
    lines.append(f"    {step['index']}. {step['app_id']}  ({step.get('tab_label', '')})")
for rej in res.get("rejected", []):        # <-- no [:N]
    lines.append(
        f"    {rej.get('index', '?')}. {rej.get('app_id') or '(invalid app_id)'}  "
        f"(rejected: {rej.get('reason', 'policy')})"
    )
```

A model can open a tab with
`{"result":{"success":true,"tests":[…100k entries…]}}` — reserved-key
stripping bounds *keys*, not list length. On every context build these loops
allocate 100k intermediate strings plus one multi-megabyte joined string before
`truncate_lines` throws nearly all of it away. Production rebuilds twice per
turn, so a single tab imposes a repeatable, invisible tens-of-MB allocation cost
for the life of the tab. The rendered context looks like an honest capped
listing, so the human in the simulator cannot see why the turn is slow.

This is not the single-giant-line family (#533/#544) or a request echo
(#274/#470/#446): the cost is the *number of rows iterated before the join*,
not the width of one field or the echoed `paths`/`working_dir` strings.

## Why it matters (vision link)

`VISION.md:24-25` — "context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid on EVERY turn. Bloat is the enemy"; `VISION.md:27`
— "Lean and fast"; `VISION.md:33` names "untruncated listings" as the waste
lens. An unbounded listing materialized on every rebuild is exactly that cost
even after the final token cap. `VISION.md:22-23` requires a human to be able to
observe the app through the simulator, but this waste is invisible there. The
fix is app-local `[:N]` caps, honoring `VISION.md:12-15` extension-only growth —
no frozen-core or `apps/_lib/` edit is needed.

## Suggested fix

App-local only; one builder session can cover both handlers:

1. In `test_selector.success_lines`, cap before the comprehension:
   `for r in (res.get("tests") or [])[:20]` and
   `for p in (res.get("unmapped_sources") or [])[:20]`. Keep the existing
   `truncate_lines` call and the full stored params unchanged.
2. In `workflow.success_lines`, cap `res.get("steps", [])[:20]` and
   `res.get("rejected", [])[:20]` (reconcile with #446's duplicate-render
   removal on the same block; do not drop the empty-plan path).
3. Do not touch `config_schema`, mode validation, the final render cap, or the
   stored result payload — those are separate filed concerns.
4. Verify by observation, not assertion (agent.md testing rules): in
   `python -m cli_service.server -s`, open each tab with a 100k-row seeded
   `result`, READ the rebuilt context, and confirm the same capped listing
   renders promptly while short honest results render byte-for-byte as before.
   Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

