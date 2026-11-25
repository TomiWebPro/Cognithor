# [P1] Timeout workers are abandoned, not cancelled: every timed-out pdf_reader / image_describe call leaks a live daemon thread

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/pdf_reader/handler.py:45-71` — local `_run_bounded()`; offending `:64-68`
  - `apps/pdf_reader/handler.py:156-158` (`PdfReader(abs_path)` call) and `:211-216` (`extract_text()` call)
  - `apps/image_describe/handler.py:64-90` — byte-identical `_run_bounded()`; offending `:83-87`
  - `apps/image_describe/handler.py:203-217` (`_ascii_thumbnail` call)
  - Contrast: `apps/python_sandbox/handler.py` (kills a child process on timeout)

## Problem

The shipped #154 fix replaced an unenforceable cooperative deadline with a
daemon-thread worker. On timeout the worker is **abandoned**, not cancelled:

```python
# apps/pdf_reader/handler.py:64-68 (identical in image_describe:83-87)
thread = threading.Thread(target=worker, daemon=True)
thread.start()
thread.join(timeout=timeout_seconds)
if thread.is_alive():
    return None, True          # worker keeps running; no cancel/registry/cap
```

`state` is captured by the worker closure, so the abandoned thread retains the
`fn` lambda, the `PdfFileReader` / PIL image object, its file handle and the
whole parsed object graph for as long as it runs. `daemon=True` only means it
will not block interpreter *shutdown*; it does not free the worker during the
life of the service. Both call sites return a clean, bounded
`{"success": False, "timeout_exceeded": True}` result and never revisit the
worker.

Read-only reproduction on this box (`_run_bounded(lambda: time.sleep(3), 0.05)`
called 5 times from a fresh process): live thread count went **1 → 6**, all
five workers still alive after the callers had returned. A model that supplies
a valid path to a slow-to-parse PDF (still below the 100 MiB pre-check) or a
large image and sets `timeout_seconds=1` can therefore spawn one unbounded
worker per turn; repeated turns grow threads and memory monotonically until the
API/CLI process degrades. Nothing in the rebuilt tab reveals the retained work —
the human sees only a normal timeout.

## Why it matters (vision link)

VISION.md:26-27 "Safe by default: ... timeouts enforced" and VISION.md:31
"Security: unjailed shell, unbounded fetch, **missing timeouts**": a timeout
that permanently retains the work it was meant to bound is not a timeout, it is
a resource-exhaustion vector reachable from an ordinary app call. VISION.md:22-23
requires a human to observe what the agent actually did — here the interface
reports a finished turn while workers keep running. This is a defect of the
shipped #154 fix (its builder note introduced `_run_bounded`), not a repeat of
#154's original cooperative-deadline problem; no open issue covers the retained
worker.

## Suggested fix

App-shaped, media dept owns both app dirs; no core or `apps/_lib/` edits.

1. Replace fire-and-forget with a killable worker: run `PdfReader()` /
   `extract_text()` / `_ascii_thumbnail()` in a short-lived child process
   (`multiprocessing` or `ProcessPoolExecutor`) and `terminate()` it on timeout,
   following the `python_sandbox` pattern. Return the existing structured
   timeout result unchanged.
2. If a process boundary is too heavy for these apps, add a bounded worker
   registry (module-level semaphore/counter, e.g. ≤2 outstanding workers per
   app): once the cap is hit, return an observable
   `{"success": false, "error": "sandbox busy"}` instead of spawning another,
   and close the file in the worker's `finally`. Never grow without limit.
3. Keep result shapes, byte/pixel caps, clamp behaviour and past-action
   summaries identical for the success path. Do not remove the deadline itself.
4. If both apps need the same mechanism, file a request in
   `proposals/_lib-requests.md` for a gate-owned bounded-worker helper rather
   than copying it (COORDINATION.md:19,24).
5. Per agent.md testing rules, observe with `python -m cli_service.server -s`:
   a normal PDF/image still renders; after several forced timeouts, thread
   count (or live worker count) stays bounded and the tab reports the busy /
   timeout state honestly.

## Builder notes

App-shaped fix (suggested fix #2), no `core/`, `api_service/`, `endpoint/`,
`apps/_lib/`, `README.md`, `BATCH-QUEUE.md` or `queues/` edit.

Both apps now cap *live* deadline workers instead of spawning one per call:
`_run_bounded` acquires one of `_MAX_OUTSTANDING_WORKERS = 2` module-level
slots before starting a daemon worker and releases it in the worker's
`finally`. When both slots are held by abandoned (timed-out) work it raises
`_SandboxBusy`, and each handler converts that into an honest, observable
result — `{"success": false, "error": "sandbox busy", "sandbox_busy": true,
"past_action_summary": ...}` — instead of growing threads/memory without
limit. The deadline itself, byte/pixel caps, clamp behaviour, success-path
result shapes and past-action summaries are unchanged. Per suggested fix #4,
a gate-owned shared helper was requested in `proposals/_lib-requests.md`
(`apps/_lib/workers.py::bounded_run`) rather than growing a third copy.

Observation (observe, don't assert wording):
- Direct `_run_bounded(lambda: time.sleep(3), 0.05)` x5 in a fresh process:
  live threads went 1 → 2 → 3, then calls 3-5 reported BUSY with no new
  worker; after the workers finished, threads returned to 1 and
  `_outstanding_workers` to 0. Same result in both apps.
- Real `execute_pdf_reader` with `PdfReader` slowed to 4 s and
  `timeout_seconds=1`: calls 1-2 → `timeout_exceeded=True`, call 3 →
  `error="sandbox busy", sandbox_busy=True`; after workers drained a normal
  read returned `success=True, page_count=1`, text `hello pdf smoke`.

Required verification:
- `python3 tests/sim_observe.py` → EXIT=0 (baseline EXIT=0); output unchanged
  apart from random ids/timestamps/temp paths; `OBSERVE SESSION COMPLETE`
  present.
- `python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
  → 22 passed (baseline 22 passed) — no new failures.
- Extra: `python3 -m pytest tests/test_apps_pdf_reader.py tests/test_apps_image_describe.py -q`
  → 6 passed.

Code fix + this status flip are one commit: `fix: 234 bound abandoned pdf/image deadline workers`.

