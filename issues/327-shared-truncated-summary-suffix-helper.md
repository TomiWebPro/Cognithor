# [P2] `past_action_summary` " (truncated)" suffix copy-pasted in 30 apps (2 already drifted)

- Status: done
- Area: leverage
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - Canonical idiom `summary + (" (truncated)" if truncated else "")` in 30 handlers, e.g. `apps/api_diff/handler.py:608-610`, `apps/code_grep/handler.py:262-264`, `apps/fetch_url/handler.py:421-423`, `apps/list_directory/handler.py:108-110`, `apps/repo_map/handler.py:677-679` (full set listed in Problem)
  - Already-drifted variants: `apps/python_sandbox/handler.py:352-355` emits `", N lines / M chars truncated"`; `apps/stage_digest/handler.py:204` emits `" (capped)"`
  - `apps/_lib/output.py` — owns `truncate_lines` / `truncate_text` but no helper that annotates a summary string
  - Sibling (distinct) issues: #245 (row-preview marker inside `build_interface` `success_lines`), #263 (`generate_interface` interface-tail marker), #279 (`get_action_summary` passthrough/failure prologue)

## Problem

Thirty handlers independently append the same human-visible truncation suffix to
the `past_action_summary` they return:

```python
# apps/api_diff/handler.py:608-610 (one of 30 byte-identical copies)
"past_action_summary": (
    f"api_diff: snapshotted '{name}' symbols={len(symbols)}"
    + (" (truncated)" if truncated else "")
),
```

The 30 canonical copies are: `api_diff`, `call_site_audit`, `change_impact`,
`code_grep`, `code_outline`, `csv_table`, `data_join`, `diagnose`, `edit_plan`,
`fetch_url`, `file_search`, `flaky_detector`, `generality_audit`, `handoff_card`,
`html_to_text`, `image_describe`, `list_directory`, `memory_search`,
`patch_sketch`, `pdf_reader`, `recipe_book`, `regression_proof`, `repo_map`,
`stage_digest`, `test_coverage_map`, `test_scaffold`, `test_selector`,
`text_diff`, `toolchain_probe`, `workflow` (all `apps/*/handler.py`).

This marker is distinct from the already-filed families: #245 is a row-preview
marker appended to `success_lines` inside `build_interface`; #263 is an
interface-tail marker appended to the rendered `generate_interface` string; #279
is the `get_action_summary` passthrough/failure *prologue*. This one is the
`" (truncated)"` suffix on the `past_action_summary` **value** itself, which
`get_action_summary()` (live since #169) surfaces into `__past_actions__` and
the rendered tabs. The copies are already drifting — `python_sandbox` emits
`", N lines / M chars truncated"` and `stage_digest` emits `" (capped)"` — so
the identical "output was capped" condition reaches the agent as three different
words. `COORDINATION.md:5` forbids app-to-app imports and gate solely owns
`apps/_lib/` (`COORDINATION.md:19,24`), so there is no authoritative place to fix
the wording: a policy change must be applied 30+ times. No open issue or
`proposals/_lib-requests.md` REQUEST names this suffix helper.

## Why it matters (vision link)

VISION.md:34 — "Leverage: missing shared helpers in `apps/_lib/` that N apps
reimplement"; N=30 here, with two variants already drifted. The summary is
rebuilt and rendered every turn (VISION.md:24-25), so an inconsistent
truncation signal misleads the human observing via the simulator
(VISION.md:35). Factoring it into `apps/_lib/` keeps the next app a one-liner,
all within extension-only growth (VISION.md:12-15).

## Suggested fix

Gate-owned, per `COORDINATION.md:19,24` — builders record a request and must not
edit `apps/_lib/` directly:

1. Gate adds `apps/_lib/output.py::mark_truncated(summary: str, truncated: bool,
   *, suffix: str = " (truncated)") -> str` returning `summary + suffix` when
   `truncated` is truthy, else `summary` unchanged; one documented canonical
   suffix.
2. Migrate all 30 canonical call sites to it (alias-friendly import, no output
   change). Pass `suffix=", N lines / M chars truncated"` for
   `python_sandbox:355` and `suffix=" (capped)"` for `stage_digest:204` so their
   output stays byte-identical, or document them as deliberate exceptions.
3. Verify by observation (`python -m cli_service.server -s`, open → execute →
   READ context): for one migrated app and one variant app, drive a capped and a
   non-capped execute and confirm the rendered `past_action_summary` /
   action-summary line is identical before and after. No `core/` change.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.
