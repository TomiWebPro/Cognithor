# [P2] pdf_reader / image_describe "timeout" is a cooperative deadline that cannot interrupt the single blocking call

- Status: open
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
(leave empty; builder fills in what it did + commit)
