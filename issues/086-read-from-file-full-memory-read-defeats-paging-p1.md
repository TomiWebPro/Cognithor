# [P1] `read_from_file` reads entire file into memory despite windowed results, defeating paging on large files

- Status: open
- Area: waste
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `apps/read_from_file/handler.py:10-12,37-49,51-80` (`execute_read_file`)
  - Contrast (bounded result/persistence already addressed): `issues/014-read-from-file-unbounded-content-result-p1.md` (done)

## Problem
`execute_read_file` enforces bounded returned content (`max_chars`, hard cap 16000) but still loads the complete file text into memory to compute totals before slicing a window:

```python
_MAX_CONTENT_CHARS = 4000
_HARD_MAX_CONTENT_CHARS = 16000
...
req_max = min(req_max, _HARD_MAX_CONTENT_CHARS)

# Read full text for total line/char metadata (bounded by file size on disk; result stays capped).
with open(resolved, "r", encoding="utf-8", errors="replace") as f:
    full = f.read()

total_chars = len(full)
line_count = full.count("\n") + ...
...
end = min(offset + req_max, total_chars)
window = full[offset:end]
```

For large files (logs, data, generated artifacts), a request for a small window (e.g. first/next 4k chars) still performs an unbounded read and allocates the full decoded string plus counts, causing high memory use and blocking I/O in the turn. This undermines the paging/offset API added to keep reads lean.

## Why it matters (vision link)
VISION.md: "Lean and fast: context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." and "Safe by default...". While returned/persisted result size is capped, per-action resource waste and latency (and potential OOM on very large files) break the expectation that windowed reads let agents/humans inspect large files incrementally through the simulator without pathological cost.

## Suggested fix
App-shaped, one-session fix in `apps/read_from_file/handler.py` (no core changes):
1. Avoid `f.read()` of the whole file for normal windowed reads. Use file size (`os.path.getsize`) for byte/char budgeting context and read only the needed region (e.g. seek and read a bounded chunk around `offset`, with encoding-safe handling) or stream-count up to the required window/metadata when cheap.
2. Preserve observable metadata fields already returned (`path`, `size`/`size_formatted`, `line_count`/`char_count` or clearly defined approximations, `offset`, `returned_chars`, `max_chars`, `truncated`, next-offset hint) so interface and past-action summaries remain truthful; if exact total line/char counts require a full scan, make that scan optional/bounded or document/compute incrementally without retaining the full content string.
3. Keep existing caps and truncation markers; ensure behavior for small files remains unchanged.
4. (Inventive optimization nobody asked for) for very large files, return an early bounded preview + `is_large_file`/advisory metadata and prefer fast byte-range reads (or `tail`-like offset from end via a new optional param) so agents can navigate huge logs efficiently without ever materializing them.

## Builder notes
(leave empty; builder fills in what it did + commit)
