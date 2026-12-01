# [P2] Four apps copy the same ReDoS guard; two copy the same SIGALRM bounded-search wrapper (already drifting)

- Status: done
- Area: leverage
- Found: 2026-11-25 by cognithor-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/code_grep/handler.py:31` — `_CATASTROPHIC_RE` (used at `:158`)
  - `apps/csv_table/handler.py:32` — `_CATASTROPHIC_RE` (used at `:164`)
  - `apps/field_extract/handler.py:57` — `_NESTED_QUANT_RE` (used at `:157`)
  - `apps/run_diagnose/handler.py:28` — `_NESTED_QUANT_RE` (used at `:283`)
  - `apps/field_extract/handler.py:60-92` — `_RegexTimeout` / `_raise_regex_timeout` / `_regex_search(pattern, text, flags, deadline)`
  - `apps/run_diagnose/handler.py:32-64` — the same three symbols, but `_regex_search(pattern, text, deadline)` (no `flags`)
  - `issues/109-user-regex-no-execution-deadline-redos.md:27` — explicitly leaves the shared helper as a future `proposals/_lib-requests.md` request; none exists
  - `COORDINATION.md:24` — builders must not edit `apps/_lib/`; write missing-helper requests to `proposals/_lib-requests.md`, which gate owns

## Problem

The same catastrophic-pattern guard is compiled, byte-for-byte, in four independent handlers (only the variable name differs):

```python
_CATASTROPHIC_RE = re.compile(r"\([^()]*(\+|\*|\{|\|)[^()]*\)(\+|\*|\{)")
#                         = _NESTED_QUANT_RE in field_extract / run_diagnose
```

Two of those apps also carry a non-trivial SIGALRM-based wall-clock search wrapper that is essentially a copy of the same ~33-line block (`_RegexTimeout`, `_raise_regex_timeout`, `signal.getsignal`/`setitimer` save-and-restore, main-thread fallback). The copies have **already drifted**:

```python
# apps/field_extract/handler.py:68
def _regex_search(pattern, text, flags, deadline: float):
    ...
    return re.search(pattern, text, flags)      # honors flags

# apps/run_diagnose/handler.py:40
def _regex_search(pattern, text, deadline: float):
    ...
    return re.search(pattern, text)             # no flags parameter at all
```

`code_grep` and `csv_table` use a different, cooperative deadline mechanism entirely, so the same policy is expressed three ways across four apps. `apps/_lib/` has no regex module, and a search of `proposals/_lib-requests.md` finds no request for one — issue #109 (the original ReDoS fix) even says at `:27` that a shared bounded-regex helper should be requested there, but nobody filed it. Open issues #109, #124, #161, #185, #208 and #222 each fix *behavior* in one app or pair; none files the shared-helper request. This is exactly the vision's leverage lens: N apps reimplementing logic that belongs in `apps/_lib/`, with drift already visible.

## Why it matters (vision link)

`VISION.md:34` — "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement." The four copies of the guard and two copies of the timer wrapper are that pattern; the `flags` divergence shows the cost. `VISION.md:27` requires "confirmations honored" and, by extension, that a safety guard behaves identically everywhere — a guard that silently drifts between apps is not one safety policy. A shared helper is extension-shaped and does not touch frozen `core/`.

## Suggested fix

One session, respecting the single-writer rule (`COORDINATION.md:24` — audit cannot edit `apps/_lib/`; gate is the sole editor):

1. File a `REQUEST: apps/_lib/regex.py` entry in `proposals/_lib-requests.md` describing `NESTED_QUANT_RE`, `RegexTimeout`, and `bounded_search(pattern, text, *, deadline, flags=0)` (main-thread SIGALRM backstop plus cooperative off-main-thread deadline), with the exact save/restore semantics and the error shape expected by callers.
2. Gate adds the module; then the four apps import the shared guard and `field_extract`/`run_diagnose` import the shared `bounded_search`, keeping each app's existing user-facing error (`_fail("regex rejected…")` / `"regex execution timeout"`). Aliases at the call sites keep the change small.
3. Verify by observation (one smoke per app, not assertions): drive a benign regex, a nested-quantifier pattern, and a catastrophic pattern through each of `code_grep`, `csv_table`, `field_extract` and `run_diagnose` in `python -m cli_service.server -s` and confirm all four reject the dangerous shape and report a bounded timeout identically. No core edit.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
