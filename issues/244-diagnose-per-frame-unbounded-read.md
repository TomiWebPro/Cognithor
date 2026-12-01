# [P1] `diagnose` explain reads ~100 MiB per execute before applying its cap

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `apps/diagnose/handler.py:325-346` (`_frame_source`; offending `fh.read(1024 * 1024 + 1)` at `:331`)
  - `apps/diagnose/handler.py:347-366` (`_mode_explain`: loops up to `rows` frames, each re-reading 1 MiB at `:365`)
  - `apps/diagnose/handler.py:440-460` (`_acquire_source`; second 1 MiB read at `:451`)
  - `apps/diagnose/handler.py:860,861,875-885` (`max_rows` clamped to 1-100; `text` read at `n*20`; `include_source` defaults True)

## Problem

In `explain` mode, `_mode_explain` extracts up to `rows` traceback frames
(`rows = _int(..., 1, 100)` at `:860`) and, when `include_source` is true (the
default at `:885`), calls `_frame_source` once per frame. `_frame_source`
resolved the path through the path-containment guard and then reads a full 1 MiB
regardless of how much of the file the snippet actually needs:

```python
# apps/diagnose/handler.py:329-341
resolved = resolve_fs_path(candidate, app_config=cfg, expect="file", must_exist=True)
with open(resolved, "rb") as fh:
    data = fh.read(1024 * 1024 + 1)      # 1 MiB per frame, before any cap
if b"\0" in data[:8192]:
    raise ValueError("binary file")
lines = data.decode("utf-8", "replace").splitlines()
...
snippet, tr, _ = truncate_text(snippet, max_chars=max(200, max_lines * 200))
```

The model-supplied `text` is read with `n*20` (≤ 20,000 chars at `:881`), enough
for hundreds of `File "...", line N, in ...` frame lines; `frames[:rows]`
(`:362`) then keeps up to 100 of them. A single execute can therefore issue
~100 × 1 MiB = ~100 MB of reads plus a `decode()`/`splitlines()` per frame
before `truncate_text` discards nearly all of it. `_acquire_source` (`:451`)
carries its own hardcoded 1 MiB read for the other modes. `resolve_fs_path` is
a path-containment guard, not a size guard, so any in-jail file is a target and
there is no cumulative byte budget.

This is the same defect class filed for `text_diff` in #224, but that issue is
scoped to `apps/text_diff/handler.py::_read_side`. #120 hardened only
`diagnose._read_text` with `byte_cap=n*2`; the two per-frame readers were left
with their own hardcoded 1 MiB reads. No open issue names `diagnose`'s
`_frame_source` / `_mode_explain` read loop.

## Why it matters (vision link)

VISION.md:26-27 "Safe by default ... network calls capped, timeouts enforced"
and VISION.md:31's security lens "unbounded fetch, missing timeouts": an
unbounded read is an unresponsive-turn vector. VISION.md:24-25 "Lean and fast"
is undermined as well — the agent pays full I/O and allocation cost for a result
that is immediately truncated. A model induced to explain a large traceback can
stall or OOM the agent turn and the human simulator observing it.

## Suggested fix

App-shaped, one session, no core or `apps/_lib/` edits:

1. Give `_frame_source` and `_acquire_source` a bounded read budget derived from
   the cap they already apply to the output (e.g. `max_lines * 200 * 4 + 8192`,
   or reuse `_read_text`'s `n*2` byte cap) and read at most `budget + 1` bytes
   with a single `fh.read(budget + 1)`.
2. Add a cumulative byte budget in `_mode_explain` so its `for fr in frames`
   loop cannot multiply the read by up to 100; once exhausted, fill remaining
   frames with a structured `skipped="source too large"` instead of reading.
3. Keep small-file snippets byte-for-byte identical and preserve the `source`,
   `resolved`, `skipped` and `truncated` fields so the interface and past
   actions stay truthful.
4. Per agent.md testing rules, observe in `python -m cli_service.server -s`: a
   normal traceback still shows source lines, and a 100-frame traceback against
   large in-jail files returns within one turn with a bounded "too large"
   marker rather than stalling the session.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.

