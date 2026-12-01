# [P1] repo_map's authoritative tab state is a hard-truncated, unparseable JSON string — the stored map can never be transplanted back

- Status: done
- Area: vision
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/repo_map/handler.py:598-602` — `_state_json()` json-dumps the whole result then hard-caps at 8,000 chars with `marker="..."`
  - `apps/_lib/output.py:7-16` — `truncate_text()` appends `" (N more chars)"` AFTER the JSON text, so the result is never valid JSON
  - `apps/repo_map/handler.py:787` — `result["state_json"] = _state_json(result)` on every execute
  - `apps/repo_map/handler.py:789-800` — that string is written into the tab's authoritative `params.state_json` at `:797`
  - `apps/repo_map/handler.py:550-559` — `_parse_state()` swallows `JSONDecodeError` and returns `None`
  - `apps/repo_map/handler.py:562-595` — `_state_from()` is the only tab-state reader and depends on `_parse_state()`
  - `apps/repo_map/handler.py:771-779` — with `_state_from()` returning `None`, execute silently re-runs `_run_map()` instead of transplanting the tab's stored map
  - `apps/repo_map/manifest.py:45` — documents `state_json` as the offline handoff field

## Problem

The one field that makes a labeled `repo_map` tab authoritative is persisted as
a truncated *string* that cannot be parsed back:

```python
# apps/repo_map/handler.py:598-602
def _state_json(state: dict) -> str:
    out, _, _ = truncate_text(json.dumps(state, ensure_ascii=False,
                                         separators=(",", ":")),
                              max_chars=8_000, marker="...")
    return out

# apps/_lib/output.py:15-16
keep = max(0, max_chars - len(marker))
return text[:keep] + marker + f" ({total - keep} more chars)", True, total

# apps/repo_map/handler.py:553-556
try:
    data = json.loads(raw) if isinstance(raw, str) else raw
except (ValueError, TypeError):
    return None
```

Observed read-only on this checkout by calling the app's real `_state_json()`
and `_parse_state()` with a 30-module map (the documented default cap):

```
full JSON chars: 16815  -> state_json chars: 8018
tail: '... module docstring describing purpose and behavior... (8818 more chars)'
json.loads FAILS: JSONDecodeError: Unterminated string starting at: line 1 column 7927
_parse_state -> None
```

`#378` measured this same app at exactly **8,018 chars** at its 30-file cap, so
the round-trip fails at normal usage, not just an extreme input. It is made
worse at `:791`/`:797`: `stored` already includes the capped `state_json`, and
`_state_json(result)` serializes that string again, so each re-execute of an
open tab nests and re-caps the already-broken value. Consequence: whenever the
map exceeds ~8k chars, `_state_from()` returns `None` and the `transplanted`
branch at `:774-779` is skipped — the agent re-scans the filesystem and ignores
the human-curated map in the tab. The offline handoff documented at
`manifest.py:45` is equally unparseable.

Non-duplication: #512 names `repo_map`'s **separate** `_json_hint()` at
`:496-499` (the `Next:`/`Focus:`/`Impact:` handoff commands), not `_state_json()`;
its fix at `:496-499` does not touch this field. #378 flags the top-level
`state_json` *echo* as wasted tokens and explicitly assumes the tab-params copy
"is read back at `:562-595`" — it never checks that the persisted string is
invalid JSON, and its `result.pop("state_json")` fix leaves the broken tab copy
in place. The invalid-JSON handoff cluster (#382/#404/#405/#407/#442) names five
other apps and different helpers. #240 fixed the same round-trip pattern only
for `evidence_synth`/`research_loop` and does not name `repo_map`.

## Why it matters (vision link)

`VISION.md:3-4` — "An agent's whole world is its open tabs; every turn the world
is rebuilt from `generate_interface()`"; `VISION.md:35-36` — "anything a human
can't observe via the simulator" is a vision break; `agent.md:20` — "State is
tabs, not transcript." The tab renders a map the human can inspect and hand off,
but the app's next execute silently discards it and re-derives a different world
from disk — the human sees a state the compute never uses. Fixing it is
app-local and keeps extension-only growth (`VISION.md:12-15`); no frozen-core
edit.

## Suggested fix

One app-shaped session, no core or `apps/_lib/` edit:

1. Stop hand-truncating the authoritative value. Persist `state_json` as a JSON
   *object* in tab params (as `answer`, `evidence_synth` and `relevance_score`
   already do), so `_parse_state()` can read it back with no `json.loads` of a
   prose-suffixed string. Keep the `modules` key so `_parse_state()`'s check at
   `:557` still passes.
2. If a hard size bound is required, cap the **fields inside** the state (e.g.
   per-module docstring/import/def lists) so the serialized object stays valid
   JSON and round-trips; add an explicit `state_truncated` flag rather than a
   trailing `" (N more chars)"`. Do not change `_json_hint()` (#512), the
   execute result echo (#378), `config_schema`, or the SSRF/path/cap logic.
3. Avoid re-serializing an already-capped string at `:791`/`:797` — persist one
   canonical object, not nested string copies.
4. Verify by observation, not assertion (agent.md testing rule 1): in
   `python -m cli_service.server -s`, execute `map` on a repo large enough to
   exceed 8k chars in an open labeled tab, then re-execute with no inline
   `sources_json` and no `working_dir`. READ the rebuilt context: the tab's
   stored map must be transplanted (`past_action_summary` starts
   `repo_map: transplanted stored map`), not a fresh filesystem scan, and the
   offline `state_json` handoff must parse with `json.loads()`.

## Builder notes
tab params persist capped state object + state_truncated flag instead of hand-truncated string (round-trips json). batch-e1 65668e6.

