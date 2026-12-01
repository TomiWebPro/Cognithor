# [P1] `image_describe` `Image.open()` and EXIF parse bypass the advertised `timeout_seconds` on the main thread

- Status: done
- Area: security
- Found: 2026-11-28 by cognithor-audit (run #audit-2026-11-28-issue-finder)
- App/core paths:
  - `apps/image_describe/handler.py:201` — the single deadline is created here
  - `apps/image_describe/handler.py:208` — `Image.open(abs_path)` runs **unbounded** on the main thread
  - `apps/image_describe/handler.py:226-233` — `img.getexif()` / `exif_obj.items()` run **unbounded** on the main thread
  - `apps/image_describe/handler.py:242-250` — first deadline check; only `_ascii_thumbnail()` is routed through `_run_bounded`
  - `apps/image_describe/handler.py:203-205` — `os.path.getsize()` only records `size_bytes`; there is no file-size cap (contrast `pdf_reader/handler.py:29`, `:176` `_HARD_FILE_BYTES`)
  - `apps/image_describe/handler.py:78-141` — reusable `_run_bounded` / `_image_busy_result` / `_image_timeout_result` helpers

## Problem

`execute_image_describe` computes one budget at `:201` but wraps only one of three
potentially-blocking Pillow calls. The other two run on the harness main thread and
never consult the deadline:

```python
# apps/image_describe/handler.py:201
deadline = time.monotonic() + timeout_seconds
...
# :208  NOT bounded, no deadline consulted
with Image.open(abs_path) as img:
    ...
    # :226-233  NOT bounded, no deadline consulted
    exif_obj = img.getexif()
    for idx, (tag, raw) in enumerate(exif_obj.items()):
        ...
    # :242-250  first check, and the ONLY bounded call
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return _image_timeout_result(...)
    rendered, timed_out = _run_bounded(
        lambda: _ascii_thumbnail(img, thumbnail_width, max_chars), remaining)
```

`Image.open()` parses the container header and allocates the decoded-image
structure (and, for formats with large ancillary/metadata chunks, reads them),
while `getexif()` parses the full EXIF/TIFF IFD tree. Neither is interruptible and
neither checks `deadline`, which is not even read until *after* both return. Unlike
`pdf_reader`, this app has no `_HARD_FILE_BYTES` pre-check: `:203-205` calls
`getsize()` only to embed `size_bytes` in the success result. A crafted image with
a large/corrupt header or EXIF block can therefore hold `timeout_seconds`
indefinitely. Because the work runs on the harness main thread, neither the
cooperative deadline nor a worker join can stop it, so the agent turn and the
human simulator both hang with no bounded error result.

This is not already filed. Done #154 introduced `_run_bounded` but scoped it to
`_ascii_thumbnail` (grayscale/resize/getdata); done #234 bounded the abandoned
worker slots; open #450 documents the same availability class for `pdf_reader`
(`decrypt()` and page-tree length) but names only that app's calls. No issue in
`issues/` mentions `Image.open`, `getexif` or EXIF at all.

## Why it matters (vision link)

`VISION.md:26-27` promises "Safe by default: ... timeouts enforced" and
`VISION.md:31` names "missing timeouts" as a first-class security lens. A timeout
that is checked only after the blocking work completes is not a timeout — it is an
availability vector reachable from an ordinary app call. `agent.md:29-33` requires a
human to observe the agent through the simulator; an unbounded main-thread call
freezes that observe loop and hides the fact that the app is still working, which
also breaks `VISION.md:22-23`. This is the same class as open #450, left unfixed on
the sibling `image_describe` path.

## Suggested fix

App-local only, no core or `apps/_lib/` edits.

1. Route `Image.open(abs_path)` and the `getexif()` / `exif_obj.items()` block through
   the existing `_run_bounded()` helper with the *remaining* budget, matching the
   `_ascii_thumbnail()` call site. Catch `_SandboxBusy` and return
   `_image_busy_result(...)`, and on expiry return `_image_timeout_result(...)`, so
   worker saturation and timeout stay observable and bounded.
2. Add a file-size pre-check mirroring `pdf_reader`'s `_HARD_FILE_BYTES` (`:29`,
   `:176`) so an oversized image is rejected before `Image.open()` is attempted.
3. Keep the pixel cap, clamp behaviour, success-path result shape and past-action
   summaries unchanged. Leave the deadline and worker-slot cap intact.
4. Observe, do not assert: in `python -m cli_service.server -s`, open the app and
   execute with a crafted slow-to-open / slow-EXIF image and `timeout_seconds=1`;
   confirm a bounded "timed out" / "sandbox busy" result appears in the tab in both
   the simulator and the runner, while a normal image still describes successfully.
   Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.
