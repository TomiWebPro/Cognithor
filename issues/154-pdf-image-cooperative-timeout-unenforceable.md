# [P2] pdf_reader / image_describe "timeout" is a cooperative deadline that cannot interrupt the single blocking call

- Status: done
- Area: security
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/pdf_reader/handler.py:87` (`PdfReader(abs_path)` parse before any deadline)
  - `apps/pdf_reader/handler.py:125, 133-139` (deadline checked only between pages; `reader.pages[idx].extract_text()` has no interrupt)
  - `apps/image_describe/handler.py:118, 130, 157-158` (deadline checked once before `_ascii_thumbnail`; the PIL grayscale/resize/getdata work it calls is unbounded within the single call)

## Problem
Both apps advertise a `timeout_seconds` but implement it as a cooperative deadline checked only *between* units of work, not around the expensive call itself:

```python
# apps/pdf_reader/handler.py:133-139
for idx in indices:
    if time.monotonic() > deadline:   # only between pages
        timeout_exceeded = True
        truncated = True
        break
    try:
        raw = reader.pages[idx].extract_text()   # single unbounded call
```

`PdfReader(abs_path)` at `:87` parses the whole file before the deadline is even created. A single crafted page (deeply nested content stream / huge embedded object) can block `extract_text()` well past `timeout_seconds`, and the loop cannot stop it mid-call. In `image_describe`, the deadline is created at `:118` and checked at `:157` before `_ascii_thumbnail`, but the actual work (`ImageOps.grayscale`, `gray.resize`, `list(gray.getdata())`, up to `_HARD_PIXELS = 40_000_000`) runs with no deadline enforcement; the guard only decides whether to *start* the thumbnail, not how long it takes.

This is distinct from existing timeout coverage: #095 is SQLite execution, #109/#124 are regex/ReDoS, and the network apps use real socket timeouts. No issue covers PDF text extraction or PIL image decompression.

## Why it matters (vision link)
VISION.md:27 "timeouts enforced" and the security lens at VISION.md:31 "missing timeouts." A timeout that cannot bound the blocking operation is not a timeout — an agent turn can stall indefinitely on untrusted input, which breaks the "Lean and fast" every-turn rebuild contract.

## Suggested fix
App-shaped, one session per app. Enforce a hard bound on the single call rather than a between-items deadline: pre-check file byte size / per-page extraction cost (reject oversized PDFs before `PdfReader`), and run the unavoidable blocking call in a worker thread with a real timeout that yields `{"success": False, "error": ..., "timeout_exceeded": True}` on expiry. Tighten the image pixel cap so one resize is bounded. Observe via the simulator with a deliberately oversized input that the app returns a failure result within the budget instead of hanging.

## Builder notes

Fixed on `build/test` (2026-11-24). Synced first: `git fetch origin && git
merge origin/main` → "Already up to date" (no conflict). Highest-numbered open
issue; no other run was working it (fix-c is P2-oldest-first on a fixed
candidate list). No `apps/_lib/`, `core/`, `sim_agent_service/`, tests,
README.md, BATCH-QUEUE.md or queues/ edits. Commit message:
`fix: 154-pdf-image-cooperative-timeout-unenforceable`.

- **`apps/pdf_reader/handler.py`:** the timeout budget now starts before any
  file I/O. Added a `_HARD_FILE_BYTES = 100 MiB` pre-check *before*
  `PdfReader(abs_path)` (pypdf parses/indexes the whole file in its
  constructor). Both the constructor and each `page.extract_text()` now run
  through a local `_run_bounded()` daemon-thread worker with the *remaining*
  budget; on expiry the app returns `{"success": False, "error": ...,
  "timeout_exceeded": True}` via `_pdf_timeout_result()` instead of hanging.
  The cooperative between-pages deadline is retained for the soft-timeout
  partial-result path.
- **`apps/image_describe/handler.py`:** lowered `_HARD_PIXELS` from 40M to
  16M so one grayscale+resize is bounded, and wrapped `_ascii_thumbnail()`
  (grayscale/resize/getdata) in the same local `_run_bounded()` helper with the
  remaining budget. Expiry returns a failure result with `timeout_exceeded`.
  Human-readable failure path and interface strings are unchanged.
- **Why a local helper:** `apps/_lib/` is gate-owned (single writer), so the
  small daemon-thread bound is duplicated locally in the two handlers rather
  than added to shared code. No shared-helper request filed — this is a
  timeout hardening fix, not a leverage issue.
- **Verification (observe, don't assert):** `python3 tests/sim_observe.py`
  exit 0 (`OBSERVE SESSION COMPLETE`);
  `python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
  → 21 passed, unchanged from the 21-passed baseline (no new failures). Both
  touched files pass `py_compile`. Observed via the simulator (`open` →
  `execute` → read context): normal PDF/image executes still succeed; a sparse
  101 MiB PDF is rejected in 0.030s with `too_large: True`. Adversarial probes
  that monkeypatch the single blocking call to sleep 5s all returned in
  ~1.001s with a 1s budget and `timeout_exceeded: True` — slow `PdfReader`
  constructor, slow `page.extract_text()`, slow `_ascii_thumbnail()`. A
  4200×4200 (17.6 MP) PNG is rejected by the tightened cap in 0.001s.
