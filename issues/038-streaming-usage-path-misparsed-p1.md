# [P1] Streaming provider usage stored under flat path key, so token/cost stats are dropped

- Status: open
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
(leave empty; builder fills in what it did + commit)
