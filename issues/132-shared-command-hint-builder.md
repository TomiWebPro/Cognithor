# [P2] "Ready-to-paste next-step command" hint builder duplicated across four apps

- Status: open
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
(leave empty; builder fills in what it did + commit)
