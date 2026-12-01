# [P1] HttpProvider streaming byte cap is bypassed by an unterminated line (unbounded buffer)

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit (run #audit-2026-11-24-issue-finder)
- App/core paths:
  - `endpoint/providers.py:15` (`DEFAULT_MAX_RESPONSE_BYTES = 5MB`), `:163` (`_parse_streaming` chosen when `is_streaming`)
  - `endpoint/providers.py:287,301-315` — cap checked only on lines yielded by `resp.iter_lines()`
  - `endpoint/providers.py:251-264` — `_read_bounded_bytes`, the *non-streaming* path, correctly counts every raw chunk
  - httpx 0.28.1 `httpx/_decoders/LineDecoder.decode` (verified on this box)

## Problem

Issue #010 (done) claimed streaming reads were capped by iterating `resp.iter_lines()`:

```python
# endpoint/providers.py:301-315
for raw_line in resp.iter_lines():
    ...
    total += len(line_bytes) + 1
    if total > max_bytes:
        raise RuntimeError(f"Response too large ... bytes_read>{max_bytes} limit={max_bytes}")
```

`total` only advances when a line is **yielded**. httpx's `LineDecoder.decode()` deliberately buffers a line with no newline and returns `[]`:

```python
if len(lines) == 1 and not trailing_newline:
    self.buffer.append(lines[0])   # grows without bound
    return []
```

So a provider that streams a body with no `\n` (or a trickle that never closes the line) yields nothing: the cap check is never reached and `LineDecoder.buffer` grows until the agent process OOMs. The size cap #010 added to the non-streaming path (`_read_bounded_bytes`, which counts every raw chunk) does **not** apply here. A `200 text/event-stream` response of hundreds of MB with a single unterminated line defeats the advertised 5 MB limit, and combines with the open #183 SSRF (`endpoint_path` is unvalidated) to make that stream attacker-selectable. The gateway is the one universal path every agent's LLM call goes through, so one hostile provider takes down all agents.

## Why it matters (vision link)

VISION.md:26-27 — "network calls capped, timeouts enforced"; VISION.md:31 lists "unbounded fetch" as a first-class security audit area. A cap that is enforced only on newline boundaries is not a cap. It also breaks VISION.md:22-23 (a human must be able to step through every app): a hang/OOM in the gateway leaves no observable turn.

## Suggested fix

`endpoint/` is frozen, so this needs the same narrow security exception used by #183/#108; keep it provider-agnostic.

1. Bound the **raw byte stream** before `LineDecoder` can buffer: iterate `resp.iter_bytes()` with a cumulative counter (as `_read_bounded_bytes` already does) and feed at most the remaining allowance into a line splitter, raising the existing `RuntimeError` with `provider`, `url` and `bytes_read>/limit` the moment the cap is exceeded.
2. Keep SSE `data:` / `[DONE]` handling, usage-path harvesting, nested `_set_nested`, content truncation, `UsageInfo` fields and the clamped `httpx.Timeout` shape unchanged — this is a read-loop fix only.
3. Observe via a local streaming endpoint that an unterminated multi-MB line is rejected at 5 MB (bounded memory, visible error) while a normal terminated SSE stream still parses identically.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.

