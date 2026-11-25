# [P1] `web_search` fallback result regex has no execution deadline (ReDoS hangs the turn)

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `apps/web_search/handler.py:18` (`_MAX_BODY_BYTES = 262144`, caps wire bytes only)
  - `apps/web_search/handler.py:284-286` (case-sensitive `HTMLParser` result path)
  - `apps/web_search/handler.py:288-300`, especially `:290` and `:294` (unguarded fallback regexes)

## Problem

`execute_web_search` caps the upstream response at 262,144 bytes and applies a
10-second socket timeout, but after parsing it runs a nested-quantifier regex
over the entire body with **no CPU deadline of any kind** (no `signal`,
`SIGALRM`, `ITIMER_REAL`, monotonic deadline or worker cap exists in the file):

```python
# apps/web_search/handler.py:288-295
if not results:
    for m in re.finditer(
        r'<a[^>]+class="[^"]*result-link[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)</tr>',
        body, re.I | re.S,
    ):
        ...
        sn_m = re.search(r'class="[^"]*result-snippet[^"]*"[^>]*>(.*?)</td>', tail, re.I | re.S)
```

The `[^>]+` / `[^"]*` and lazy `(.*?)` groups under `re.S` backtrack
super-linearly when the body holds many near-matching anchors that never reach
a `</tr>`. Measured locally with the exact pattern from `:290`:

| repeated `<a class="result-link" href="h">t</a>` | body bytes | match time |
|---|---|---|
| 100 | 3.7 KB | 0.08 s |
| 200 | 7.4 KB | 0.67 s |
| 400 | 14.8 KB | 5.1 s |
| 800 | 29.6 KB | > 20 s (timed out) |

Scaling is roughly 8x per doubling (~O(N^3)); a ~7000-repeat body still fits
under the 262 KB wire cap and stalls the turn effectively forever. The parser
path at `:284-286` does not save this: `_DDGLiteResultsParser.handle_starttag`
matches class tokens **case-sensitively** (`apps/web_search/handler.py:201`
`"result-link" in classes`), while the fallback compiles with `re.I`. A body
using `class="RESULT-LINK"` and no `</tr>` therefore forces the fallback while
still matching it. The HTTP timeout bounds `opener.open`, not Python-side regex
work, and `_compact_result_fields` at `:302` runs only after the loop. Both
`AgentRunner` and the simulator hang identically, with no structured error and
nothing a human can observe in the rebuilt context.

This is the same ReDoS class as #109, #124, #161, #185 and #208, but those fix
other apps (`user_regex`, `field_extract`, `step_check`, `run_diagnose`,
`code_grep`/`csv_table`). `web_search` was never given a guard, and no open
issue covers it.

## Why it matters (vision link)

VISION.md:26-27 "network calls capped, **timeouts enforced**"; VISION.md:31
security lens "missing timeouts"; VISION.md:22-23 "a human must always be able
to step into the agent's shoes" — a hung turn cannot be rehearsed in the
simulator.

## Suggested fix

App-shaped, one session, no core edits:

1. Preferred: delete the fallback at `:288-300` and return the existing bounded
   "no results" shape when the parser finds nothing (unknown markup is an
   honest `result_count: 0`, not a reason to run a hostile regex).
2. If the fallback must stay, route `:290` and `:294` through the proven
   `apps/field_extract/handler.py:53-92` pattern: a one-shot `SIGALRM` /
   `ITIMER_REAL` deadline with handler and timer restored in `finally`, plus the
   cooperative monotonic deadline fallback for off-main-thread execution. On
   timeout return a structured partial/no-results result, never a bare
   `re.error` or a hang.
3. Optionally make the parser class-token check case-insensitive
   (`apps/web_search/handler.py:201,208`) so markup variations are handled by
   the linear parser instead of the regex.
4. Per agent.md testing rules, observe in `python -m cli_service.server -s`: a
   body of ~2000 uppercase-class anchors with no `</tr>` must produce a
   structured result within ~1 s, while a normal lite.duckduckgo.com page still
   yields results.

## Builder notes

Fixed on `build/test` in one commit (`fix: #222 remove unbounded web_search fallback regex`).
Applied the issue's preferred fix: deleted the nested-quantifier `re.finditer` fallback
at former `:321-333` (it ran an unbounded ReDoS over the whole 262 KB body whenever
the parser found nothing), so unknown markup now yields the existing bounded
`result_count: 0` shape. Made `_DDGLiteResultsParser` class-token checks
case-insensitive (lowercased token set) so casing variations stay on the linear
HTMLParser path and still yield results. No core / `_lib` / frozen-dir edits.

Observation (`/tmp/opencode/obs222/run.py`, offline stubbed opener, agent.md
"observe, don't assert"): a 2000-anchor uppercase-class body with no `</tr>`
returned `success=True` in 0.072 s (the old regex path measured >20 s at just
800 repeats); normal lite pages with both upper- and lowercase class tokens
still returned one correctly parsed result with title/url/snippet.
`python3 tests/sim_observe.py` exited 0 and
`python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
reported 22 passed / no new failures, both before and after the change.

