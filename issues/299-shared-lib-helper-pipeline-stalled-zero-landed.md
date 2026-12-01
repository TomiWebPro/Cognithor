# [P1] The `apps/_lib/` shared-helper pipeline is stalled: 34 requests, 0 landed, 40 handlers carrying 92 "local stand-in" copies, and falsely-`done` helper issues

- Status: done
- Area: leverage
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/_lib/` — still only `fs.py`, `interface.py`, `output.py`, `path_guard.py` (+ `__init__.py`); none of the ~30 requested helper names exist there
  - `proposals/_lib-requests.md` — 34 `## REQUEST:` sections; every status is `open — filed by the fix loop…`, `pending gate`, or `accepted by gate (2026-11-17) — queued for gate implementation` — **zero** say the helper was built or merged
  - 40 `apps/*/handler.py` files carry 92 "local stand-in / until gate lands / gate-owned" marker comments, e.g. `apps/api_diff/handler.py:24,58,76`, `apps/call_site_audit/handler.py:33,56,150`, `apps/change_brief/handler.py:118`, `apps/change_impact/handler.py:28,69,90`
  - Builder notes of `done` helper issues explicitly state no helper and no consumer migration happened: `issues/106`, `issues/201`, `issues/206`, `issues/221`, `issues/181`, `issues/089`, `issues/159`, `issues/167` (e.g. #106: "no `_lib/` edit and no app-handler change was needed")
  - Downstream drift this causes: open #272 (11 `_as_list` copies disagree), #287 (two apps commit state on failure), #263 (two truncation-marker spellings), #284 (`_regex_search` with vs without `flags`), #201 (NaN/inf guard dropped in one `_float`)

## Problem

The pattern for a leverage finding has become: normalize a local copy, file a request in `proposals/_lib-requests.md`, mark the issue `done`, and leave every app importing its own stand-in. Because the gate never lands the helper, the same family is re-audited and re-fixed by a fresh builder run a few issue-numbers later. Concretely:

- `apps/_lib/` contains 4 modules; a grep for any requested helper (`as_bool`, `coerce_int`, `coerce_float`, `cap_field_ex`, `word_tokens`, `collect_source_paths`, `capped_json`, `json_line`, `str_list`, `agent_now`, …) returns no definition.
- `proposals/_lib-requests.md` has 34 requests, the oldest "accepted by gate (2026-11-17) — queued for gate implementation" ones still unbuilt months later.
- 40 handlers / 92 markers still host the stand-ins, so VISION.md:34's "N apps reimplementing what belongs in `apps/_lib/`" is not a set of isolated findings — it is the steady state of the whole pipeline.

This is not any of the 9 open per-helper issues (#245, #263, #270, #271, #272, #279, #281, #284, #287): each requests *one* helper and documents that one family's drift. None observes that 0 of ~34 prior requests ever landed, or that ~18 `done` helper issues are mislabeled. Filing another single-helper issue feeds the same loop; the systemic cause is unfile-worthy only if you assume the existing per-helper issues will be resolved — their builder notes show they will not be.

## Why it matters (vision link)

VISION.md:34 — "leverage: missing shared helpers in `apps/_lib/` that N apps reimplement." COORDINATION.md:5 — apps may import only `AppHandler` + `apps._lib.*`; COORDINATION.md:19 — gate is the sole editor of `apps/_lib/`. VISION.md:12-15 — growth is extension-only, so a helper that lives in 40 handlers instead of `_lib/` is a direct violation of the one rule. The false-`done` convention also corrupts the audit→builder channel defined in `issues/README.md`: a builder sees `done` and skips work that was never performed.

## Suggested fix

Gate-owned (per COORDINATION.md:19), scoped so one run can make real progress rather than landing all 34 at once:

1. Land the highest-leverage family first — `apps/_lib/params.py` with `as_bool` (12 apps), `coerce_int`/`coerce_float` (40+ call sites), `as_dict`/`as_list` (9), `str_list`/`split_list` (9) — in one commit, then mechanically swap the marked stand-in imports in those apps. The markers were deliberately placed for import-swap migration with no behavior change.
2. In a second pass, do the same for `output.py::cap_field_ex`/`capped_json`/`json_line`, `text.py::word_tokens`, `scan.py::collect_source_paths`, and `fs.py` display/glob helpers.
3. Change the issue convention so a leverage issue may flip to `done` only when the helper exists in `apps/_lib/` and at least one consumer imports it; "request filed + stand-in marked" gets a distinct status. This stops the false-done churn.

Verify by observation (`python -m cli_service.server -s`, one smoke per touched app): rendered previews, truncation flags and rejected-input errors must be byte-identical before and after each import swap; run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.

