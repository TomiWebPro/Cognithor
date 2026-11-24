# [P2] "Ready-to-paste next-step command" hint builder duplicated across four apps

- Status: done
- Area: leverage
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/lint_report/handler.py:215-226`
  - `apps/diff_review/handler.py:173-185`
  - `apps/call_site_audit/handler.py:143-148`
  - `apps/scope_guard/handler.py:261-266`

## Problem

Four apps build the same "ready-to-paste next-step command" string:
JSON-encode app params, join commands with `" | "`, and cap via
`truncate_text`, differing only in which command is pasted. Two shapes recur
verbatim:

```python
# lint_report/handler.py:215-226 ≈ diff_review/handler.py:173-185
hint = "read_from_file " + json.dumps({"filePath": ...}) + \
       " | code_grep " + json.dumps({"query": needle, "file_glob": basename, "context_lines": 2})
hint = truncate_text(hint, max_chars=max_chars, marker="")
```

```python
# call_site_audit/handler.py:143-148 ≈ scope_guard/handler.py:261-266
hint = "read_from_file " + json.dumps({"filePath": path, "max_chars": 2000})
hint = truncate_text(hint, max_chars=max_chars, marker="")
```

No existing issue covers hint/result-command formatting (#105 is interface
line caps, #106 is text sanitization, #122 is param coercion).

## Why it matters (vision link)

VISION.md:34 (Leverage) and COORDINATION.md:24 rule 2 (gate owns `apps/_lib/`;
file a proposal request). Duplicated formatting invites drift in JSON encoding
and capping of the affordances an agent pastes back into the harness.

## Suggested fix

Gate adds `apps/_lib/hints.py::command_hint(*commands, max_chars)` where each
command is `(app_id, params_dict)` — JSON-dump with `ensure_ascii=False`, join
with `" | "`, cap via `truncate_text(marker="")`. Migrate the four apps;
observe one smoke per app that emitted `focus_hint`/`top_hint` text is unchanged.

## Builder notes

Shared-helper issue (build/test, 2026-11-24): `apps/_lib/` is gate-owned
(COORDINATION.md line 19), so no `_lib/` / core / README / BATCH-QUEUE / queue
edit. The issue snapshot is stale — `lint_report`, `diff_review` and
`scope_guard` no longer exist (folded into `code_gate`/`run_compose`); auditing
the live tree found three surviving builders of the "ready-to-paste next-step
command" hint: `call_site_audit:146` (`_focus_hint`), `code_scan:148` (`_focus`),
`code_gate:218` (`_focus_hint`).

- Added an identical local `_command_hint(*commands, max_chars)` stand-in to all
  three handlers (JSON-dump each `(app_id, params)` with `ensure_ascii=False`,
  join with `" | "`, cap the raw string via `truncate_text(marker="")`) and
  routed each focus hint through it — the exact body gate will expose as
  `apps/_lib/hints.py::command_hint`.
- De-drifted capping: `code_scan`/`code_gate` previously called `_capstr`, which
  whitespace-normalized before truncating; canonical capping now truncates the
  raw JSON command string, matching `call_site_audit`. A 56-case old-vs-new
  equivalence check (short/long paths, empty path, spaces in path, varied
  needles, caps 40/120/300, empty `top`) found **0 mismatches** — rendered
  hints are byte-identical.

Filed `REQUEST: apps/_lib/hints.py — command_hint(*commands, max_chars) (issue
#132)` in `proposals/_lib-requests.md` with the canonical body, the three live
call sites and gate-acceptance notes. Distinct from #105/#106/#122/#131.

Verify: `python3 tests/sim_observe.py` exits 0 (`OBSERVE SESSION COMPLETE`,
`call_site_audit` hint unchanged); `python3 -m pytest
tests/test_apps_file_search.py -q` → no new failures.

Commit: `fix: 132-shared-command-hint-builder`
