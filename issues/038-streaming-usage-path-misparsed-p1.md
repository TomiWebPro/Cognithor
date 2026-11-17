# [P1] Streaming provider usage stored under flat path key, so token/cost stats are dropped

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit
- App/core paths:
  - `endpoint/providers.py:154-166` (usage extraction via `_navigate`)
  - `endpoint/providers.py:223-261` (`_parse_streaming`)

## Problem
Non-streaming responses return the full parsed JSON as `usage_data`, so `_navigate(usage_data, self.record.response_usage_*_path)` works for dotted paths like `usage.prompt_tokens`. Streaming accumulates usage differently:

```python
usage_data: dict = {}
...
if self.record.response_usage_output_path:
    val = _navigate(chunk, self.record.response_usage_output_path)
    if val is not None:
        usage_data[self.record.response_usage_output_path] = val
return "".join(content_parts), usage_data, total
```

This stores values under the literal path string key (e.g. `{"usage.completion_tokens": 42}`) but callers still do `_navigate(usage_data, path)` which expects nested objects. Result: input/output token counts (and any path-based usage fields) resolve to 0 for streaming providers, even when chunks contain usage data.

## Why it matters (vision link)
Accurate per-turn accounting is needed to keep the harness lean and observable. Dropping streaming usage understates token consumption/cost and weakens context/capacity awareness in a system where "context is rebuilt every turn" and efficiency matters (VISION.md: lean and fast, bloat is the enemy).

## Suggested fix
In one session, normalize streaming usage storage to the same shape `_navigate` expects:
1. When a usage value is found, set it into `usage_data` at the nested path (mirror the path segments) or accumulate into a structure compatible with existing `response_usage_input_path` / `response_usage_output_path` lookups.
2. Handle the case where usage arrives in a dedicated final chunk (possibly nested differently than content chunks) without breaking content assembly or size limits.
3. Keep non-streaming behavior unchanged; verify with a scripted/observed streaming-style parse path that reported usage tokens match the chunk payload for dotted paths.

## Builder notes
Fix dept run (build/fix), synced via clean `git merge main` first (fast-forward
230a964..74c7587, no conflicts).

Selection: all three open P0s are app-local in dept-owned dirs (#088 net
`apps/fetch_url`, #095 fs `apps/sqlite_query`, #099 dev `apps/python_sandbox`) —
off-limits to fix per COORDINATION.md hard rule 4 / dept ownership. Oldest open
P1 #015 needs gate-owned `apps/_lib/` (sole editor — skip); #021 was already
fixed by the f83f747 checkpoint (runner `_do_close_tab` already records the same
past-action payloads as the simulator); #023/#030/#031 are dept-owned fs apps;
#026/#036 were already subsumed by the #018 interface-render cache + advance_turn
note tick. #038 is the oldest open issue with a concrete, still-present defect
in fix-owned code (`endpoint/providers.py`), so it was worked here.

Implemented in `endpoint/providers.py`:
- Added module-level `_set_nested(obj, dotted_path, value)` to write a value at
  a dotted path as nested dicts (the shape `_navigate` expects).
- `_parse_streaming` now harvests ALL configured usage paths
  (`response_usage_input_path`, `response_usage_output_path`,
  `response_usage_cost_path`) from every streamed chunk — including a dedicated
  final usage-only chunk — and stores each with `_set_nested` instead of under
  the literal flat path key. Previously only the output path was read and it was
  stored flat (`{"usage.completion_tokens": 9}`), which `_navigate` could never
  resolve, so streaming input/output/cost always reported 0.
- Non-streaming `_parse_json` / `usage_data` shape untouched; content assembly,
  SSE `data:` handling, `[DONE]`, and max-bytes cap unchanged.

Core change was unavoidable in the sense that there is no app-shaped fix: the
defect is entirely in the fix-owned HTTP provider's streaming usage parser,
not in any dept-owned app dir or gate-owned `apps/_lib/`.

Verified (observe, don't assert):
- Focused streaming observation (`/tmp/opencode/obs_038.py`, fake SSE chunks +
  final usage-only chunk): content='Hello world', usage_data=
  `{"usage":{"prompt_tokens":17,"completion_tokens":9,"cost":0.0042}}`;
  `_navigate` now resolves input=17, output=9, cost=0.0042. Before-fix shape
  (flat keys) resolved to None/None. Non-streaming shape unchanged (output=6).
- `python3 tests/sim_observe.py`: exit 0, full output read — all manifests OK,
  whole interactive session completes with no exception, ends
  `OBSERVE SESSION COMPLETE`.

Commit: `fix: #038 normalize streaming usage paths so token/cost stats resolve`.
