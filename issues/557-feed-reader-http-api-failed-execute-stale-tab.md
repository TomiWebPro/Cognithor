# [P1] `feed_reader` / `http_api` failed executes never persist to labeled tabs — stale success world survives

- Status: done
- Area: vision
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/feed_reader/handler.py:619-626` — `tab_label = ...; if tab_label and result.get("success"):` gates the only `_update_tabs` write on success.
  - `apps/feed_reader/handler.py:597` — `lines.append(f"  Error: {result.get('error', 'Unknown error')}")` — the failure renderer branch exists but is unreachable for stored state.
  - `apps/http_api/handler.py:622-630` — same success-only guard on the only `_update_tabs` write.
  - `apps/http_api/handler.py:548` — same unreachable `Error:` renderer branch.
  - `apps/fetch_url/handler.py:580-589` — `_attach_tab_update(..., state=_persisted_state(result))` persists on **every** outcome (the #061 fix); this is the pattern the two apps lack.
  - `issues/061` (done) fixed this defect in `fetch_url` only; `issues/445` (open) filed it for `web_search` only; neither names `feed_reader` or `http_api`.

## Problem

Both handlers emit tab state only when `result["success"]` is truthy:

```python
# apps/feed_reader/handler.py:619-626  (http_api/handler.py:622-630 is identical in shape)
tab_label = params.get("_tab_label") or params.get("tab_label")
if tab_label and result.get("success"):
    stored = {k: v for k, v in result.items() if not k.startswith("_")}
    result["_update_tabs"] = [
        {"app_id": "feed_reader", "tab_label": tab_label,
         "params": {"result": stored}}
    ]
return result
```

Every `success=False` exit — empty URL, blocked destination, DNS/transport error, bad HTTP status, timeout — returns with no `_update_tabs`. Because tabs are the authoritative world rebuilt on every turn (`agent.md:20`), a labeled tab that last succeeded keeps replaying its old feed items / HTTP body forever after a failed call, with no `Error:` line. The renderers already know how to show the failure (`handler.py:597` / `:548`), but the payload that would reach that branch is never emitted.

Verified by calling the real handlers on this checkout (offline, no network):

```
feed_reader.execute({"url": "", "_tab_label": "T"})
  -> success=False, has _update_tabs=False, error='url is required'
http_api.execute({"base_url": "", "_tab_label": "T"})
  -> success=False, has _update_tabs=False, error='base_url is required ...'
fetch_url.execute({"url": "", "_tab_label": "T"})
  -> success=False, has _update_tabs=True   (the #061 behavior)
```

Concretely: open a labeled `feed_reader` tab, execute a real feed so its items render, then retry the same tab with an invalid URL. The rebuilt context still shows the previous items as if the second fetch succeeded; a human in the simulator sees the same false world, and the model can cite rows from a call that failed.

Non-duplication:
- #061 (done) fixed exactly this in `apps/fetch_url` and explicitly names no other app; #445 (open) filed the same defect for `apps/web_search` and says its fix is `apps/web_search/handler.py:450-459` only. This finding is the remaining two apps in the same family, with their own file:line refs and their own renderers.
- #208/#471/#472 are about network body/timeouts in these apps, not failure-state persistence; #444 caps post-execute row counts but does not touch failures; #274/#416 cover uncapped request echoes, which is a different defect.

## Why it matters (vision link)

`VISION.md:22-23` — "every turn the world is rebuilt from `generate_interface()` … a human must always be able to step into the agent's shoes"; `VISION.md:35-36` — "anything a human can't observe via the simulator" is a vision break. A tab that silently shows stale success results after a failure is an unobservable state error, not just cosmetic wording. This is an app-local fix (COORDINATION.md:23 — no core edits).

## Suggested fix

In both handlers, emit `_update_tabs` for **every** labeled outcome, not just successes:

1. Build a compact non-`_` snapshot for failures (`success`, `url`/`base_url`, `error`, `status` when present, and `past_action_summary` if useful) and attach it via the same `{"app_id": ..., "tab_label": ..., "params": {"result": stored}}` payload on both success and failure paths. Keep the immediate `execute()` return byte-identical (the tab update is additive, as in #061).
2. Optionally factor the identical attach logic into `apps/_lib/interface.py` — but only if the shared helper does not change either app's observable result shape; the audit notes this as a possible follow-up, not a prerequisite.
3. Verify by observation, not assertion (`agent.md` rule 1): in `python -m cli_service.server -s`, open a labeled tab, execute a success, then force a failure (empty URL / blocked destination) and read the rebuilt context — it must show `Error: ...` and no stale rows, on every turn. Repeat for both apps; confirm the no-label case and the execute return are unchanged.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.

