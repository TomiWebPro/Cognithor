# [P2] Tab-result rehydration `params["result"] or params["last_result"]` copy-pasted in 52 handlers (1 already drifted)

- Status: done
- Area: leverage
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - Identical line `if result is None: result = params.get("result") or params.get("last_result")` inside `generate_*_interface()` in 52 handlers:
    - `apps/agent_chat/handler.py:227`, `apps/agent_mail/handler.py:307`, `apps/api_diff/handler.py:643`, `apps/call_site_audit/handler.py:406`, `apps/change_impact/handler.py:616`, `apps/code_gate/handler.py:783`, `apps/code_grep/handler.py:372`, `apps/code_outline/handler.py:419`, `apps/code_scan/handler.py:999`, `apps/commit_message/handler.py:353`, `apps/context_audit/handler.py:359`, `apps/cron_job/handler.py:283`, `apps/csv_table/handler.py:326`, `apps/data_join/handler.py:398`, `apps/data_profile/handler.py:450`, `apps/edit_file/handler.py:224`, `apps/edit_plan/handler.py:518`, `apps/feed_reader/handler.py:568`, `apps/fetch_url/handler.py:497`, `apps/file_search/handler.py:214`, `apps/file_watch/handler.py:235`, `apps/flaky_detector/handler.py:414`, `apps/git/handler.py:385`, `apps/handoff_card/handler.py:286`, `apps/html_to_text/handler.py:211`, `apps/http_api/handler.py:518`, `apps/image_describe/handler.py:296`, `apps/launch_decision/handler.py:694`, `apps/list_directory/handler.py:131`, `apps/memory_search/handler.py:131`, `apps/notify/handler.py:484`, `apps/patch_apply/handler.py:395`, `apps/patch_sketch/handler.py:453`, `apps/pdf_reader/handler.py:310`, `apps/plan_rehearsal/handler.py:636`, `apps/plan_validate/handler.py:703`, `apps/python_sandbox/handler.py:396`, `apps/read_from_file/handler.py:187`, `apps/recipe_book/handler.py:280`, `apps/regression_proof/handler.py:526`, `apps/reminder/handler.py:324`, `apps/repo_map/handler.py:699`, `apps/sqlite_query/handler.py:479`, `apps/stage_digest/handler.py:262`, `apps/test_coverage_map/handler.py:532`, `apps/test_scaffold/handler.py:331`, `apps/test_selector/handler.py:365`, `apps/text_diff/handler.py:181`, `apps/toolchain_probe/handler.py:668`, `apps/web_search/handler.py:402`, `apps/workflow/handler.py:251`, `apps/write_to_file/handler.py:139`
  - Already-drifted sibling: `apps/search_pool/handler.py:271` — `result = params.get("result") if isinstance(params, dict) else None` (no `last_result` fallback, different guard)
  - `apps/_lib/interface.py:33-53` — `build_interface(app_id, tab_label, request_lines, result, success_lines, empty_hint)` takes the already-resolved `result`, so every caller must reimplement the read-side resolution itself; no `tab_result()` helper exists
  - `proposals/_lib-requests.md` — no entry for result rehydration (grep of `last_result` / `tab_result` / `rehydrate` finds none)

## Problem

Fifty-two `generate_interface()` renderers open with the same two-line
read-side resolution:

```python
# apps/agent_chat/handler.py:223-227 (representative; byte-identical in 51 others)
def generate_agent_chat_interface(params, tab_label, result: Optional[dict] = None) -> str:
    lines = [app_header(_APP_ID, tab_label), status_open(), ""]
    if result is None:
        result = params.get("result") or params.get("last_result")
```

The shared renderer `build_interface()` in
`apps/_lib/interface.py:33-53` already centralizes header/status/request/
success/error scaffolding, but it accepts a *resolved* `result` param — so
the "read `result`, else fall back to `last_result`" decision is repeated 52
times outside the helper. One app has already forked: `search_pool:271`
reads only `params["result"]` and silently drops the `last_result` fallback,
so a tab restored via `last_result` renders `not_executed(empty_hint)` there
but a result in the other 51 apps. A policy change to this signal (e.g.
changing the fallback key, adding a sanitizer, honoring a "cleared" marker)
must be applied 52 times, with no authoritative place to do it:
`COORDINATION.md:5` forbids app-to-app imports and `COORDINATION.md:19,24`
makes the gate the sole owner of `apps/_lib/`.

Distinct from the filed issues: `issues/050` and `issues/071` cover the
*write-side scaffolding* that shipped `build_interface(result=...)` and do
not name the `result`/`last_result` resolution; `issues/089` covers only
`attach_tab_update` (write side); `issues/364` is a *security* finding about
a model forging `params.result` / `last_result` as untrusted state and adding
a render cap — it explicitly preserves both keys and does not request a
shared resolution helper; `issues/527` covers the *failure-result builder*,
not the read path. None names this pattern.

## Why it matters (vision link)

`VISION.md:34` — "Leverage: missing shared helpers in `apps/_lib/` that N
apps reimplement"; N=52 here, with one sibling (`search_pool`) already
drifted into different behavior. The interface is rebuilt on every turn
(`VISION.md:24-25`), so divergent resolution gives the human two different
readings of the same tab state through the simulator (`VISION.md:22-23`).
Factoring the resolution into a gate-owned helper keeps the next app a
one-liner and is entirely within extension-only growth (`VISION.md:12-15`).
This is a helper gap, not a core change.

## Suggested fix

App-shaped; the gate owns `apps/_lib/` (`COORDINATION.md:19,24`), so a builder
must record a request and must NOT edit `_lib/` directly:

1. Record a request in `proposals/_lib-requests.md` for a helper in
   `apps/_lib/interface.py`, e.g.
   `tab_result(params: dict) -> Optional[dict]` that returns
   `params.get("result") or params.get("last_result")` with one canonical
   guard, and either have `build_interface()` accept `params` and resolve
   internally or keep the explicit `result` param and call the helper at all
   52 sites.
2. In the same builder run (without touching `_lib/`), normalize
   `apps/search_pool/handler.py:271` to the canonical resolution so it stops
   dropping the `last_result` fallback — this is the one observable behavior
   fix and must be verified by opening a web-search tab with `last_result`
   seeded.
3. After the gate lands the helper, migrate all 53 call sites (52 canonical
   + `search_pool`) to it in one sweep; confirm rendered output is unchanged
   byte-for-byte for tabs that carry `result`, and corrected only for
   `search_pool`'s `last_result` case.
4. Observe, don't assert (agent.md testing rules): in
   `python -m cli_service.server -s`, open one app from each shape (canonical
   `result`, `last_result` fallback, neither) and READ the rebuilt context;
   run `python3 tests/sim_observe.py` and read the full output. No `core/`
   change.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.
