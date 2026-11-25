# [P2] Model-controlled `tab_label` is rendered unbounded in every tab header every turn and survives the only compaction guardrail

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths: apps/_lib/interface.py:11-13; core/app/app_manager.py:60-70,540-541,601,646,658-661; core/agent/runner.py:731-733,835-848

## Problem

`open_app` accepts a model-supplied `tab_label` with no length validation
(`core/agent/runner.py:731-733,835-848`; `core/app/app_manager.py:601,646`). The raw
value is stored verbatim (`app_manager.py:658-661`) and embedded in the tab header that
`generate_interface()` renders on **every** context rebuild:

```python
# apps/_lib/interface.py:11-13
def app_header(app_id, tab_label=None):
    label = f" ({tab_label})" if tab_label else ""
    return f"[{app_id}]{label}"
```

The fallback renderer does the same (`core/app/app_manager.py:541`), and
`_format_section()` prepends `[tab N] ` to that header once per assembled tab.

Unlike an oversized body, the header is **not** removable by the #041 compaction
guardrail — `_compact_tab_section` keeps the entire first line verbatim:

```python
# core/app/app_manager.py:60-70
header, sep, body = text.partition("\n")
if not sep or not body:
    return text
hidden = len(text) - len(header)
return f"{header}\n  {_CONTEXT_COMPACT_MARKER.format(n=hidden)}"
```

Verified: `app_header("fetch_url", "L"*10000)` produces a 10,014-char header; after
`_compact_tab_section` the full label is still present. A single 10,000-char label costs
roughly 2,500 tokens **per turn, for every turn the tab stays open**, with no bound. The
value is attacker/model-controlled via the brace-parsed `open_app` command, so it is a
direct per-turn context-budget amplification.

## Why it matters (vision link)

Violates VISION.md:33 ("verbose interfaces, untruncated listings, duplicate context") and
VISION.md:24-25 ("every wasted token in `generate_interface()` is paid on EVERY turn.
Bloat is the enemy"). It also defeats the existing #041 global compaction fix, so there
is no safety net.

## Suggested fix

Cap `tab_label` at the point it is accepted/persisted (e.g. a shared helper in
`apps/_lib/` used by the `open_app` path, and/or a cap in `apps/_lib/interface.py:app_header`
plus the fallback at `app_manager.py:541`) to a small fixed maximum in characters, with a
`"... [truncated]"` suffix. Apply the same cap before writing `tab_label` to
`agent_open_apps`. Confirm in `tests/sim_observe.py` that an over-long label is shortened
in the rendered header and that the shortened header stays bounded after compaction
triggers. No new core capability is introduced — this is a bound on an existing field.

## Builder notes
Fixed on `build/test` (core-only, gate-owned `apps/_lib/` untouched). Added
`_cap_tab_label` (`_MAX_TAB_LABEL_CHARS = 120`, `... [truncated]` suffix) in
`core/app/app_manager.py`; applied it in `open_app` (the shared runner /
simulator / `_open_tabs` choke point, before the DB INSERT) and again in
`_generate_interface`, so the header handed to the gate-owned `app_header`
helper and the core fallback renderer is bounded even for labels already
stored in `agent_open_apps`. Added a #242 observation block to
`tests/sim_observe.py`: a 10,000-char label is persisted at 120 chars, the
rendered header stays short, and the header remains bounded after #041
compaction (compaction keeps the first line verbatim); the full label never
appears in context.
Verification: `python3 tests/sim_observe.py` exit 0 (observed the #242 line);
`python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
= 21 passed, no new failures.
Commit: `fix: #242 cap model-supplied tab_label before persist and render`.

