# [P1] Timed-out bounded workers never release their sandbox slot — two slow PDF/image calls permanently brick both apps

- Status: done
- Area: security
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/pdf_reader/handler.py:51-94` — `_MAX_OUTSTANDING_WORKERS = 2` at `:51`, slot claimed at `:74`, slot released only at `:83-85`, timeout return at `:90-91` (busy result at `:97-103`)
  - `apps/image_describe/handler.py:69-112` — byte-identical `_run_bounded()`; cap at `:69`, claim at `:92`, release at `:101-103`, timeout return at `:108-109` (busy result at `:115-123`)
  - `issues/234-*` (Status: done) — introduced this cap as its fix; its Builder notes explicitly acknowledge the workers are abandoned rather than cancelled

## Problem

The #234 fix capped live workers at 2 and said the slot is "released in the worker's `finally`". That is true only for workers that *finish*. The timeout branch returns while the worker is still alive, so the decrement in the worker's `finally` never runs for an abandoned worker:

```python
# apps/pdf_reader/handler.py:71-91 (identical in image_describe:89-109)
with _worker_lock:
    if _outstanding_workers >= _MAX_OUTSTANDING_WORKERS:
        raise _SandboxBusy("sandbox busy")
    _outstanding_workers += 1
...
def worker():
    ...
    finally:
        with _worker_lock:
            _outstanding_workers -= 1          # only runs if worker FINISHES
thread = threading.Thread(target=worker, daemon=True)
thread.start()
thread.join(timeout=timeout_seconds)
if thread.is_alive():
    return None, True                          # slot leaks here
```

A worker that hangs inside `PdfReader()`/`extract_text()` or PIL `Image.open()`/EXIF decode below the byte pre-check (the tasks open #450/#502 are about those uncapped main-thread calls) keeps its slot for as long as it runs. Two such calls consume both slots and every later `execute` returns `{"success": false, "error": "sandbox busy", "sandbox_busy": true}` for the life of the process — there is no eviction path and no way for the agent or operator to reclaim a slot. A model can trigger this in two turns by supplying crafted files with a low `timeout_seconds`. The busy result looks like an ordinary honest error in the tab, so a human rehearsing in the simulator cannot tell the app has been permanently disabled. This is a regression introduced by the shipped #234 fix, not the original thread-leak problem #234 covered.

## Why it matters (vision link)

VISION.md:26-27 — "Safe by default: ... timeouts enforced" and VISION.md:31 — security lens includes "missing timeouts". A timeout must bound the caller's cost, not turn into a permanent denial of service of the app itself. VISION.md:22-23 — a human must be able to step into the agent's shoes via the simulator; an app that silently reports "busy" forever breaks that observability. The fix stays extension-only (VISION.md:12-15): both handlers are media-dept-owned, so no frozen-core edit is needed.

## Suggested fix

1. In both `_run_bounded()` copies, decrement `_outstanding_workers` under `_worker_lock` on the `thread.is_alive()` timeout branch before returning `(None, True)`, so a claimed slot is reclaimed even when the worker is abandoned. Keep the worker-thread leak itself as a separately acknowledged limitation (#234's original scope).
2. Preferably, run `fn` in a short-lived child process and `terminate()` it on timeout (as `apps/python_sandbox/handler.py` does), so neither the thread nor its file handle/object graph is retained — then the slot release is natural.
3. If a shared helper is wanted, request a gate-owned `apps/_lib/workers.py::bounded_run` (already requested in #234's Builder notes); do not edit `apps/_lib/` from a builder run (COORDINATION.md hard rule 2).
4. Verify by observation, not assertion (agent.md testing rules): in `python -m cli_service.server -s`, force two timeouts in each app, confirm the next legitimate call succeeds and the busy count returns to 0; run `python3 tests/sim_observe.py` and read the full output. Keep existing result shapes and byte caps unchanged.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.

