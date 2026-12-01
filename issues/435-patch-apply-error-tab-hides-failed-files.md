# [P2] patch_apply failure tab hides the blocked file and reason

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-app-audit-a (relay A, patch_apply review)
- App/core paths:
  - `apps/patch_apply/handler.py:404-423` (`success_lines` builds `Blocked:`/`changed` rows), `:425-432` (`build_interface` call)
  - `apps/_lib/interface.py:47-50` (error branch renders only `error_line`)
  - `apps/patch_apply/handler.py:341,344,360` (generic error strings), `:282,296,302,310,313,319,326` (per-file reasons)

## Problem
On any failed execute, `build_interface` skips the app's `success_lines`
callback and renders only the generic error sentence. The specific, already-
computed per-file diagnosis lives in `failed_files` and never reaches the tab.

Reproduced on this box (one hunk whose context does not match the file):

```
result: {"success": false, "hunks_failed": 1,
         "failed_files": [{"path": "f.txt", "reason": "1 hunk(s) failed context match"}],
         "error": "One or more hunks failed context matching or paths were blocked; no files written."}
tab:    [patch_apply]
          Status: Open

          Error: One or more hunks failed context matching or paths were blocked; no files written.
```

Measured with cl100k_base: failed execute result 144 tokens, failed tab 28
tokens — of which **zero** identify the file or reason that must be fixed. The
same happens for a path-guard/service-path denial, a binary/oversized file, or
a mixed patch where one file applied and another failed (the `changed` rows are
hidden too). The tab is rebuilt every turn, so the model that must correct the
diff sees no usable failure detail unless it re-reads the earlier result; a
human stepping through the simulator sees the same unhelpful tab.

`issues/178` fixed runner-vs-simulator error *provenance* and is done; it does
not cover what an app renders in its own tab on failure. No existing issue
names `patch_apply`'s error branch (dossier: only #105, #136, #191, #231, #288,
#338 touch this app).

## Why it matters (vision link)
`VISION.md:22-23` — a human in the simulator must see what the agent sees; here
both see a tab that omits the actionable failure. `VISION.md:24-25` — the tab is
paid every turn, so the fix must add failure-only lines, not static prose. A
failed apply is the normal loop in a diff-driven coding session: without a named
file and reason the agent guesses, re-applies, or rewrites whole files.

## Suggested fix
App-shaped, no core/`_lib`/`tests` edit by the auditor:
1. In `generate_patch_apply_interface()` (`handler.py:391-433`), build the
   `Blocked: <path> (<reason>)` and per-file `changed` rows once, outside
   `success_lines`, and render them for failed results as well. Because
   `build_interface` (`apps/_lib/interface.py:47-50`) calls the callback only on
   success, either pass a second "any result" callback (if gate adds one) or
   append those rows to the returned interface text when `result` is present
   and `success` is false.
2. Keep the existing caps (`failed_files[:4]`, `changed[:6]`, `_cap_lines` 50)
   and the concise wording; do not add a new error paragraph. Cost is ~20 tokens
   on failing turns only, zero on success or the empty tab.
3. Add one smoke test next to `test_no_diff_fails_cleanly`
   (`tests/test_apps_patch_apply.py:81-94`): dry-run a hunk with mismatched
   context and assert the rendered tab contains the failing path and
   `failed context match`, not just the generic error.
4. Observe in the simulator that both a context mismatch and a denied path show
   `Blocked:` in the rebuilt tab, while a clean dry-run is byte-identical.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.
