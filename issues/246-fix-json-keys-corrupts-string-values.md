# [P1] `fix_json_keys()` corrupts string values containing `,word:` — commands silently dropped in both dispatch paths

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `core/agent/command_input.py:53` (`_BARE_KEY_RE = re.compile(r'(\{|\,)\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*:')`)
  - `core/agent/command_input.py:56-58` (`fix_json_keys()` regex-substitutes the **entire** block, with no JSON-string state)
  - `core/agent/command_input.py:97-99` (`parse_json_block(..., fix_keys=True)` applies it before `json.loads`)
  - `core/agent/runner.py:326-333` (parse failure is swallowed: `i = brace_pos + 1; continue`)
  - `core/agent/runner.py:190-195` (leftover raw JSON is then recorded as a free-form assistant past action)
  - `sim_agent_service/simulator.py:335-340` (embedded parser calls shared scanner with `fix_keys=True`)
  - `sim_agent_service/simulator.py:436-453` (whole-input `_fix_json_keys`; on failure falls into "Nothing matched")

## Problem

The shared bare-key fixer rewrites any `,identifier:` substring **inside a JSON string value** as if it were an object key. Reproduced locally with the checked-in helper:

```
IN : {"command":"create_note","title":"t","content":"hello,world: yes"}
FIX: {"command":"create_note","title":"t","content":"hello,"world": yes"}
ERR: JSONDecodeError Expecting ',' delimiter: line 1 column 56 (char 55)
```

Other confirmed failures (all ordinary prose punctuation):

```
{"command":"write_diary","content":"met,alice: at 3pm"}            -> JSONDecodeError
{"command":"set_alarm","time":"in 5m","message":"call bob,dave: urgent"} -> JSONDecodeError
{command: "wait", duration: 5}                                     -> parses fine (the intended case)
```

Both dispatch paths then lose the command silently rather than reporting it:

- **Simulator** (`simulator.py:440-453`): `json.loads` fails on the corrupted whole input, no embedded commands are extracted, and `{"error": "Nothing matched with the available command"}` is returned — no note/diary/alarm is created.
- **Production** (`runner.py:326-333`): the `JSONDecodeError` is caught and scanning resumes after the opening brace; the block stays in the response, `visible_results` is empty, and `runner.py:190-195` records the raw command JSON as a free-form assistant past action that is re-rendered every turn via `__past_actions__`.

This also affects embedded free-form commands (the production wire format) and any `execute` action with a string parameter containing `,name:`.

## Why it matters (vision link)

VISION.md:5-6 promises that **any** model can drive the harness through brace-parsed text; agent.md:20-22 says tool calls are brace-parsed text and "command JSON exact — parsing is brittle." A routine colon after a comma in note/diary/message content makes a well-formed command undecodable. VISION.md:22-23 and :36 require a human to be able to step into the agent's shoes via the simulator — here the human's command vanishes in **both** paths with no observable error about the real cause, and the raw JSON leaks into per-turn context. This is not drift (both paths fail identically); it is a break of the protocol the whole harness is built on.

## Suggested fix

Core-unavoidable: the corruption happens in the single shared helper before either handler is reached, so no app-dir or `apps/_lib/` fix is possible.

1. In `core/agent/command_input.py`, make `fix_json_keys()` string-aware: reuse the `in_string`/`escape` state machine already in `parse_json_block()` (lines 77-102) and apply `_BARE_KEY_RE` only outside JSON string literals — or quote bare keys only at positions that scanner identifies as key positions. Keep `parse_json_block`'s public signature and the `fix_keys` flag unchanged.
2. Leave both call sites as-is; they already share the helper, so the fix repairs runner, simulator whole-input, and simulator embedded blocks at once.
3. Verify by observation (agent.md testing rules): drive `create_note` with content `"hello,world: yes"` and the embedded free-form variant through `python -m cli_service.server -s` and through a production `_handle_commands_in_order` trace. Both must create the note, return a result payload, and leave no raw command JSON in past actions. Add one smoke case to `tests/sim_observe.py`.
4. Note this is distinct from open #232 (whole-input escaped quotes) and closed #067/#101/#111 (which consolidated the parser and treated the fixer as correct).

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.

