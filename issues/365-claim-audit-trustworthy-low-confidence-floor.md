# [P2] claim_audit reports `trustworthy=yes` for low-confidence claims

- Status: done
- Area: vision
- Found: 2026-11-26 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/claim_audit/handler.py:286-288` (`trustworthy` check uses `caps["threshold"]` as an absolute confidence floor)
  - `apps/claim_audit/handler.py:779` (`threshold` = `confidence_delta`, default 15, range 1–50)
  - `apps/claim_audit/handler.py:259-262` (same knob's intended use: eroded/escalated *delta* detection)
  - `apps/claim_audit/handler.py:219` (drift confidence is an integer 0–100)
  - `apps/claim_audit/handler.py:298-304` (the verdict and `next_action` derived from it)

## Problem

`confidence_delta` is a *change* threshold: it decides whether a claim's
confidence dropped/rose enough between snapshots to be `eroded`/`escalated`
(`:259-262`). The same value is reused as an absolute confidence floor in the
`trustworthy` verdict:

```python
# apps/claim_audit/handler.py:286-288
trustworthy = (not flipped and not contested and all(
    v["stance"] != "uncertain" and (v["confidence"] is None or v["confidence"] >= caps["threshold"])
    for v in latest))
```

Drift confidences are integers on a 0–100 scale (`:219`), and `threshold`
defaults to 15. Any stable, non-uncertain claim rated 15–100 therefore counts
as trustworthy. Reproduced against `execute_claim_audit()` with two snapshots of
one claim at confidence 20, stance `supported` in both:

```
trustworthy: True   verdict: trustworthy=yes
row: {'key':'id:c1','status':'stable','confidence_delta':0,
      'history':['t1:supported(20)','t2:supported(20)'], ...}
```

Because `next_action` is empty whenever `trustworthy` is true (`:303`), the app
actively tells the agent *not* to re-research a claim it rated 20/100. The
`challenge` mode already has the right idea with `min_confidence` (default 60,
`:423`, `:780`); drift does not use it.

## Why it matters (vision link)

`VISION.md:22-23` — every app must be human-drivable through the simulator; a
human rehearsing this flow sees a "trustworthy=yes" verdict on a claim the
agent itself scored 20/100 and follows the wrong next step. `VISION.md:24-25` —
a false all-clear suppresses the re-research handoff, so the agent either
propagates a weakly-supported claim or spends extra turns later discovering it.
This is a wrong agent-facing verdict, not a style or naming nit.

## Suggested fix

One-session, app-shaped change in `apps/claim_audit/handler.py` only:

1. Keep `caps["threshold"]`/`confidence_delta` solely for `eroded`/`escalated`
   (`:259-262`).
2. Introduce a separate absolute floor for `trustworthy` — reuse the existing
   `min_confidence` knob (`caps["min_conf"]`, default 60, `:780`) already used
   by challenge mode, i.e. `v["confidence"] >= caps["min_conf"]` at `:287`.
   Keep the `is None` branch (missing confidence is not a reason to flag
   untrustworthy).
3. Expose `min_confidence` in the manifest `config_schema` (it is currently
   read but undeclared) so an admin can tune the floor; this costs zero
   context tokens.
4. Add a regression test in `tests/test_apps_claim_audit.py`: two stable
   snapshots of a claim with confidence 20 must yield `trustworthy is False`,
   while the same claim at confidence 80 stays `True`.
5. Verify in the simulator (`python -m cli_service.server -s`): run drift with
   a low-confidence claim and confirm the rendered tab shows
   `Trustworthy: no` plus the reopen-research `Next:` hint.

No core or `apps/_lib/` edit needed.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

