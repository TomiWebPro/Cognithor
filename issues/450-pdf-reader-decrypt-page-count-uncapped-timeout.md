# [P1] `pdf_reader` `decrypt()` and page-tree length bypass the advertised `timeout_seconds` on the main thread

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #audit-2026-11-27-issue-finder)
- App/core paths:
  - `apps/pdf_reader/handler.py:170` — the single deadline is created here
  - `apps/pdf_reader/handler.py:191-194` — `PdfReader(abs_path)` **is** bounded via `_run_bounded`
  - `apps/pdf_reader/handler.py:202-219` — `reader.decrypt()` runs **unbounded** on the main thread
  - `apps/pdf_reader/handler.py:221-224` — `len(reader.pages)` runs **unbounded** on the main thread
  - `apps/pdf_reader/handler.py:249-254` — per-page `extract_text()` **is** bounded via `_run_bounded`
  - `apps/pdf_reader/handler.py:60-94`, `:97-119` — reusable `_run_bounded` / `_pdf_busy_result` / `_pdf_timeout_result` helpers

## Problem

`execute_pdf_reader` computes a single budget at `:170` and wraps only two of the
four potentially-blocking pypdf calls in the local `_run_bounded` worker:

```python
# apps/pdf_reader/handler.py:170
deadline = time.monotonic() + timeout_seconds
...
# :191-194  bounded
reader, timed_out = _run_bounded(lambda: PdfReader(abs_path), deadline - time.monotonic())
...
# :202-224  NOT bounded, no deadline consulted
encrypted = bool(getattr(reader, "is_encrypted", False))
if encrypted:
    try:
        decrypted = reader.decrypt(password or "")      # <-- unbounded, main thread
    except Exception as e:
        return {"success": False, "error": f"Decryption failed: {e}", ...}
    ...
try:
    page_count = len(reader.pages)                      # <-- unbounded, main thread
except Exception as e:
    return {"success": False, "error": f"Could not read pages: {e}", ...}
```

Done #154 introduced `_run_bounded` for the constructor and `extract_text()`, and
done #234 bounded the leaked worker slots, but neither touched these two calls.
In pypdf, `decrypt()` verifies attacker-controlled `/O` / `/U` entries (RC4 passes
for AlgV4, hashes for AlgV5) sized by the document, and `len(reader.pages)`
walks the page tree. Both therefore ignore the deadline entirely: a crafted
encrypted PDF well under the 100 MiB `_HARD_FILE_BYTES` cap (`:29`, `:176`) can
hold `timeout_seconds` indefinitely. Because the work runs on the harness main
thread, neither the cooperative deadline nor a worker join can interrupt it, so
the agent turn and the human simulator both hang with no bounded error result.

## Why it matters (vision link)

`VISION.md:26-27` promises "timeouts enforced" and `VISION.md:31` names
"missing timeouts" as a first-class security lens. `agent.md:29-33` requires
that a human observe the agent through the simulator; an unbounded main-thread
call freezes that loop. This is the same availability class done #154 fixed for
the constructor and page text, left open on the encrypted-PDF path. It is not
#234 (abandoned worker threads), #375 (per-turn text replay waste), or #352
(missing `pypdf` requirement), none of which mention `decrypt()` or page-tree
length.

## Suggested fix

App-local only, no core edit. In `apps/pdf_reader/handler.py`, route both calls
through the existing helper with the *remaining* budget, matching the two
bounded call sites:

```python
decrypted, timed_out = _run_bounded(
    lambda: reader.decrypt(password or ""), deadline - time.monotonic())
if timed_out:
    return _pdf_timeout_result(abs_path, timeout_seconds, "decrypting the PDF")
...
page_count, timed_out = _run_bounded(
    lambda: len(reader.pages), deadline - time.monotonic())
if timed_out:
    return _pdf_timeout_result(abs_path, timeout_seconds, "walking the PDF page tree")
```

Catch `_SandboxBusy` and return `_pdf_busy_result(abs_path)` as the other call
sites do, so worker saturation stays observable. Leave the constructor and
`extract_text()` paths unchanged.

Observe, do not assert: in `python -m cli_service.server -s`, read a crafted
encrypted PDF with `timeout_seconds=1` and confirm a bounded
"PDF read timed out … decrypting" / "sandbox busy" result appears in the tab in
both the simulator and the runner, while a normal password-protected PDF with
the correct password still reads successfully. Run `tests/sim_observe.py` and
read the full output.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.

