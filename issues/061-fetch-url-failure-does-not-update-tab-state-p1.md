# [P1] `fetch_url` does not update labeled tab state on non-success failures (stale/unobservable tab)

- Status: done
- Area: vision
- Found: 2026-11-16 by cognithor-audit
- App/core paths:
  - `apps/fetch_url/handler.py:186-205` (`FetchUrlHandler.execute` emits `_update_tabs` only when `tab_label and result.get("success")`)
  - `apps/fetch_url/handler.py:150-177,178-185` (`execute_fetch_url` returns `success: False` for destination-policy/validation/resolution/transport exceptions and URL parse/host failures)
  - `apps/fetch_url/handler.py:126-149` (HTTP error responses return `success: True, ok: False, ...` so they do update tabs today)
  - `apps/fetch_url/handler.py:207-258` (`generate_fetch_url_interface` can render error states when a `result` is present)

## Problem
`FetchUrlHandler.execute` only persists a labeled tab update on successful-shaped results:

```python
tab_label = params.get("_tab_label") or params.get("tab_label")
if tab_label and result.get("success"):
    stored = {k: v for k, v in result.items() if not k.startswith("_")}
    result["_update_tabs"] = [{"app_id": "fetch_url", "tab_label": tab_label, "params": {"result": stored}}]
```

(`apps/fetch_url/handler.py:196-205`)

`execute_fetch_url` returns `success: False` for several failure classes (e.g. missing/unsupported URL/method, blocked destination policy, DNS/URL resolution errors, and general request exceptions; see `apps/fetch_url/handler.py:150-185`). For these cases, no `_update_tabs` operation is emitted, so an open labeled `fetch_url` tab keeps its previous `params.result` (or remains "Not executed yet") instead of reflecting the latest failure. `generate_fetch_url_interface` already supports rendering `Error: ...` when a result is supplied (`apps/fetch_url/handler.py:250-251`), but the failing execution never stores that result into tab state.

Note: HTTP error responses currently return `success: True, ok: False` (`apps/fetch_url/handler.py:126-149`) and therefore do trigger tab updates; the inconsistency is specific to `success: False` failures.

## Why it matters (vision link)
`VISION.md`: "Every app human-drivable through the simulator..." and the simulator/human must be able to observe what the agent sees. A tab that does not reflect the most recent fetch failure hides the real outcome from the rebuilt context, making simulator-driven observation misleading and forcing users to infer state from transient outputs instead of the tab interface (vision break in observability; also wastes debugging turns).

## Suggested fix
One-session, app-local fix in `apps/fetch_url/handler.py`:
1. Emit `_update_tabs` for labeled tabs on all execute outcomes (including `success: False`) so `params.result` always reflects the latest attempt; keep stripping internal `_` fields as today.
2. Preserve existing behavior/shape for success and HTTP-error cases; ensure stored failure results remain compact and include the key observable fields already returned (`url`, `error`, `past_action_summary`, and `ok/status/final_url` when present).
3. (Inventive, nobody asked for) Include a lightweight `attempt` metadata field in stored/rendered results (e.g. timestamp or monotonically increasing counter per labeled tab when prior result exists) so humans can immediately distinguish a fresh failure from stale prior state in the interface during simulator observation.
4. Verify via `python main.py -s`: open a labeled `fetch_url` tab, trigger a blocked/invalid request (e.g. localhost or malformed URL) and confirm the tab interface updates to show the error instead of staying "Not executed yet"/stale.

## Builder notes
App-shaped fix in `apps/fetch_url/handler.py` only — no core, `apps/_lib/`, README, BATCH-QUEUE, queue, or manifest edits. The net lane only writes `tests/`, so the `fetch_url` app dir had no active builder conflict.

What changed:
- `FetchUrlHandler.execute` no longer passes `condition=lambda res: bool(res.get("success"))` to `_attach_tab_update`. A labeled `fetch_url` tab now gets a `_update_tabs` payload on **every** outcome, including the `success: False` classes (missing/unsupported URL, unsupported method, blocked destination policy, DNS/resolution failure, too many redirects, and general transport exceptions). HTTP error responses (`success: True, ok: False`) were already persisting and are unchanged.
- `_persisted_state` (issue #056) still derives the stored snapshot, so failure results stay compact (no `body` on failures; internal `_` keys stripped) and keep the observable fields already returned (`success`, `ok`/`final_url` when present, `url`, `error`, `past_action_summary`). The immediate `execute()` return is unchanged.
- The shared `build_interface()` already renders an `Error: ...` line for any stored failed result, so persisting it makes the latest failure visible in the rebuilt context. Updated the `_attach_tab_update` docstring accordingly. No `attempt` counter was added (execute params carry no prior tab state, and a module-level counter would be non-authoritative — cf. issue #115); the stored `error`/`past_action_summary` already distinguishes a fresh failure.
- Chose the minimal app-local fix rather than issue #015/#053's shared-helper approach, which would require editing gate-owned `apps/_lib/` (explicit HARD RULE).

Verification (observe, not assert):
- Targeted simulator observation: opened labeled tab `FetchTest` (context showed "Not executed yet"); executed `ftp://example.org` → `success=False`, `_update_tabs` emitted with stored result `{"error": "Only http/https URLs are supported", "success": false, "url": "ftp://example.org"}`, and the rebuilt context showed `Error: Only http/https URLs are supported`. A second blocked-destination failure (`http://127.0.0.1:9/hello`) replaced it with `Error: Blocked destination host/IP (not public): 127.0.0.1`. Direct-handler success path still persists normally; failure calls always carry `_update_tabs`.
- `python3 tests/sim_observe.py` → exit 0, full session read (`### fetch_url: open=opened success=False ...`, `### fetch_url tab in context`, `OBSERVE SESSION COMPLETE — read the above as the agent would.`), no handler exceptions.
- `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new failures (baseline was 3 passed).
- Code fix commit: `f70186a` — `fix: 061-fetch-url-failure-does-not-update-tab-state-p1`.
