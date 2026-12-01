# [P1] `HttpProvider.chat` applies unguarded `int()`/`float()` to provider-supplied usage fields — one non-numeric usage value kills an otherwise-successful agent turn

- Status: done
- Area: security
- Found: 2026-12-01 by cognithor-audit (issue-finder)
- App/core paths:
  - `endpoint/providers.py:181-190` — `input_tokens=int(_navigate(usage_data, self.record.response_usage_input_path) or 0)`, `output_tokens=int(_navigate(usage_data, self.record.response_usage_output_path) or 0)`, `info.cost = float(_navigate(usage_data, self.record.response_usage_cost_path) or 0.0)`; no try/except around `int()`/`float()`, no numeric validation
  - `endpoint/providers.py:42-60` — `_navigate()` returns the raw leaf value verbatim (string / nested object / list / bool / number); only a `None` leaf is converted (and `or 0`/`or 0.0` then maps falsy `0`/`""`/`None` to the default)
  - `endpoint/providers.py:324-335` — `_parse_streaming` stores `_navigate(chunk, path)` values verbatim into `usage_data` via `_set_nested`, so a streamed chunk can place any JSON type at a usage path; `json.loads` in `endpoint/providers.py:135-142` accepts any provider JSON
  - `endpoint/providers.py:277-285` — `_parse_json` returns `usage_data = data` (full provider body); the usage leaf the admin-configured `response_usage_*_path` resolves to is provider-controlled
  - `endpoint/models.py:26-28` / `endpoint/database.py:33,45,57,71` — `response_usage_input_path` / `response_usage_output_path` / `response_usage_cost_path` are admin-settable strings defaulting to `usage.prompt_tokens` / `usage.completion_tokens` / `usage.input_tokens` / `usage.output_tokens`; nothing constrains the resolved value to a number
  - `core/agent/runner.py:180-203,243-248` — `AgentRunner.run` calls `self.endpoint_mgr.chat(...)`; any exception is recorded as a `status="failed"` run row and **re-raised**; there is no bounded-result fallback for usage-parse failure
  - `core/agent/runner.py:358-366` — `AgentRunner.run_loop` catches `Exception` from `run()`, retries `max_consecutive_failures`, then re-raises; it never recovers because the provider returns the same non-numeric field every turn

## Problem

`HttpProvider.chat` builds `UsageInfo` with `int(...)` / `float(...)` applied to whatever `_navigate` extracts at the configured usage path. `_navigate` only special-cases a `None` leaf; `int(... or 0)` only neutralizes falsy values (`0`, `""`, `None`, `{}`, `[]`, `False`). Any truthy non-numeric value at the path makes Python raise, and nothing in `chat`, `_read_json_body`, `_parse_streaming`, `run`, or `run_loop` converts that into a bounded outcome:

```python
# endpoint/providers.py:181-190
info = UsageInfo(
    input_tokens=int(_navigate(usage_data, self.record.response_usage_input_path) or 0),     # ValueError / TypeError
    output_tokens=int(_navigate(usage_data, self.record.response_usage_output_path) or 0),   # ValueError / TypeError
    duration_ms=elapsed, model=model, ...,
)
...
if self.record.response_usage_cost_path:
    info.cost = float(_navigate(usage_data, self.record.response_usage_cost_path) or 0.0)     # ValueError / TypeError
```

`int()` raises `ValueError` for a non-numeric string (`"N/A"`, `"1.5"`, `"1.9"`) and `TypeError` for a nested object/list; `int("1.5")` and `int("1.9")` raise even though the JSON number `1.5`/`1.9` would not, and a provider-sent `NaN`/`Infinity` token (Python `json.loads` accepts these even though strict JSON forbids them) makes `int(nan)` raise `ValueError`. A provider-sent `true` does **not** raise but is silently counted as `1`. `float()` likewise raises `ValueError` on non-numeric strings like `"N/A"` and `TypeError` on non-scalars (`float("1.5")` itself is fine), but `float("nan")`/`float("inf")` do **not** raise — a `"nan"`/`NaN` cost silently becomes a non-finite `UsageInfo.cost`, which then poisons `record_run(cost=...)`, `run_loop`'s `total_cost`, and `__context_window__`/usage accounting; the token fields already crash first on `int(nan)`.

Reproduced on current `main` with the provider's transport mocked so `_read_json_body` returns a well-formed chat response whose `usage` block is non-conformant, then `HttpProvider.chat` called directly, and separately a minimal `AgentRunner.run` driven with that provider:

```
=== usage variants (well-formed chat body, usage.prompt_tokens := X) ===
X='N/A'   -> ValueError invalid literal for int() with base 10: 'N/A'
X='1.5'   -> ValueError invalid literal for int() with base 10: '1.5'   (string; JSON 1.5 would NOT raise)
X='1.9'   -> ValueError invalid literal for int() with base 10: '1.9'
X=[1]     -> TypeError int() argument must be a string, a bytes-like object or a real number, not 'list'
X={'x':1} -> TypeError int() argument must be a string, a bytes-like object or a real number, not 'dict'
X=true    -> 1   (bool is int subclass; not a crash but silently counted as 1 token)
X=1.9     -> 1   (silently truncated)
X=12      -> 12
X=None    -> 0

=== streaming variant (chunk ... "usage":{"prompt_tokens":"N/A",...}) ===
same ValueError out of _parse_streaming -> chat
```

The LLM content itself was complete and parseable; the turn dies purely on accounting. `_navigate` returns `None`→`0` only when the leaf is absent/`null`, not when it is present-but-non-numeric. `_parse_json` already does `str(content)`, and `_parse_streaming` already tolerates non-JSON lines (`except json.JSONDecodeError: continue`) — usage extraction is the one unguarded spot.

## Why it matters (vision link)

- **VISION.md "universal LLM gateway"** (`endpoint/`, `HttpProvider`, "One generic `HttpProvider` serves all vendors"; `agent.md:21-23`; VISION "**ANY model** — including small local ones with no tool-use API"). The gateway is explicitly meant to route to arbitrary vendors and **small local models**; non-standard or non-conformant `usage` blocks (extra keys, `null`, numeric-as-string, `"n/a"`, `usage` as `null`, `usage` missing entirely — only the last two are safe today) are common from local servers, proxies and test doubles. A single bad `usage` field on an otherwise-successful response makes every agent turn `status="failed"` with **no observable agent-facing output**.
- **VISION.md:31 (security lens)** + `agent.md` testing rule #1/#3 ("observe output, don't assert it"; a human must be able to step into the agent's shoes). Usage data comes from a third-party/admin-configured endpoint; the model and operator cannot tell whether a turn failed because of content or because of a non-numeric accounting field. `agent.md`-style "compact observable result + refreshed context" is bypassed entirely — `run()` re-raises; `run_loop` retries then re-raises (`max_consecutive_failures`); `run_loop`'s `status="max_turns"`/`"completed"` is never reached.
- **Distinct from existing issues.** Not a duplicate of done **#038** (`streaming usage stored under flat key` → token counts resolve to 0; this is `int()` raising on a present non-numeric value in both streaming and non-streaming, and `float()` on cost); not **#010** (unbounded response read), **#216** (streaming byte-cap bypass), **#227**/**#471**/**#472** (timeouts / no total wall-clock / trickling body), **#183** (absolute `endpoint_path` SSRF), **#38** family; no open issue names `int(_navigate(...))`, `ValueError`/`TypeError` on `usage.*`, or `float(...)` on `response_usage_cost_path`. The handler-exception isolation in `_do_execute` (#047/#309) does **not** cover this: `chat()` runs *before* any handler/`_do_execute`, and `run()`/`run_loop` re-raise. (Separate, smaller, same function: provider-supplied `usage.input_tokens`/`output_tokens`/`cost` as `bool` is silently counted, and `float("nan")`/`float("inf")` cost is not rejected; folded into the same hardening.)

## Suggested fix

One session, `endpoint/`-only (no app shape can patch a frozen shared gateway; core change unavoidable, same as done #038/#010/#039 touched `endpoint/providers.py`):

1. Add a small shared coercion, e.g. `_as_count(value) -> int` and `_as_cost(value) -> float`, used at `providers.py:181-190`. `_as_count`: accept real `int` (not `bool`), real `float` that `math.isfinite` and `>= 0` (truncate/round, never negative), numeric string that parses via `float()` then the same finite/non-negative check (so `"12"`→12, `"12.0"`→12, `"1.9"`→1, `"nan"`/`"inf"`/`"N/A"`/`""`→0, nested/list/bool→0); return `0` on any failure. `_as_cost`: accept real finite `float`/`int` (not `bool`) and numeric string via `float()`, reject `nan`/`inf`, return `0.0` on any failure.
2. Wrap the `UsageInfo(...)` construction so usage extraction can never raise; content must still be returned. Keep already-parsed `usage_data` semantics; do **not** change `_navigate`, `_parse_json`, `_parse_streaming` storage (that would re-touch done #038). Optionally harvest nothing new for streaming.
3. Defense in depth for `float("nan")`/`float("inf")` cost: ensure `info.cost` is finite before `record_run(...)` in `core/agent/runner.py` and before `run_loop` accumulates `total_cost` (no open issue covers non-finite provider cost; open #303 covers non-finite `time_config.ratio`, a different field).
4. Verify by observation, not assertion (agent.md rule #1): drive `_dispatch` and `AgentRunner.run`/`run_loop` with a stub provider whose `chat` returns a well-formed chat body with `usage.prompt_tokens` / `usage.completion_tokens` / `usage.cost` (or `usage.input_tokens`/`output_tokens` per `response_usage_*_path`) set to each of `"N/A"`, `"1.5"`, `"1.9"`, `1.5`, `[1]`, `{"x":1}`, `true`, `null`, `"nan"`, `"inf"`, absent; READ that the turn completes, content is returned, `__past_actions__`/`__context_window__` rebuild, token counts are `0`/sane integers (not bool, not negative, not `nan`), and `status="completed"` (not a failed run row + re-raise). Same for a streamed `usage` chunk. Run `tests/sim_observe.py` and read full output.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.
(leave empty; builder fills in what it did + commit)
