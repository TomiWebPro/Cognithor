# Proposal: `question_intake` (net)

Status: accepted by gate (2026-11-18) — built by dept/net (commit 3f18fcf, net-check #6661 PASS) and merged to main by gate (2026-11-18); live in `apps/question_intake/`, checked off in `BATCH-QUEUE.md` and listed in README. See `proposals/README.md`.

## Purpose (the weakness)
The research loop has an app for nearly every step *after* a goal is fixed:
`query_planner` decomposes a goal into sub-queries and tracks coverage,
`search_pool`/`source_rank`/`relevance_score` gather and rank candidates,
`claim_extract`/`evidence_matrix`/`claim_verdict` mine and weigh evidence, and
`answer_seed`→`answer_draft`→`answer_outline`→`answer_review` deliver a cited,
structured answer. What none of them does is check that the **question itself is
well-specified before budget is spent**:

1. **Vague metrics are silently reinterpreted.** "What's the best X?" contains
   no comparison dimension. `query_planner` happily emits queries for whichever
   interpretation the agent happened to pick this turn, and because context is
   rebuilt every turn the interpretation drifts (VISION.md lens #3 — every
   wasted token is paid EVERY turn). The agent answers "fastest" on Monday and
   "cheapest" on Tuesday for the same question.
2. **Missing scope corrupts every downstream gate.** "Recent changes" with no
   time window, "here" with no place, "all users" with no population — the
   evidence is gathered off-scope, yet `answer_review` checks goal coverage
   against the *agent's own captured goal*, so a mis-scoped goal passes review
   and `temporal_audit`/`generality_audit` can only flag the symptom (stale
   source, over-general claim), not the root cause (the question was never
   scoped).
3. **Multi-part and deictic questions lose parts.** "Compare X and Y, and also
   tell me Z", or a question that says "it"/"the new one", is re-split by hand
   on every turn; parts get dropped and a human stepping into the simulator
   sees no record of which interpretation was chosen.

`question_intake` is a deterministic, offline, tab-state **research-loop front
gate**: from a raw question string it detects underspecification against fixed
cue tables, emits capped `ambiguities` rows and ready-to-paste clarifying
questions, resolves flags the human supplied via `assumed_scope` into explicit
assumptions, and renders a `refined_goal`, a `parts` list (the input
`answer_outline` wants), a `ready` flag and ready-to-paste `query_planner` /
`answer_outline` params. It never fetches, never executes, and never writes to
another tab. It is deliberately distinct from `query_planner` (decomposes an
already-given goal), `answer_outline` (structures an already-known question),
`scope_guard` (diff file membership) and `generality_audit` (claim quantifier
vs. evidence population).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "question_intake",
    "name": "Question Intake",
    "description": (
        "Per-agent tab-state research-loop front gate: detect underspecification "
        "in a raw user question (vague metrics, missing scope, deictic references, "
        "multi-part intents) against fixed cue tables; emit capped ambiguity rows, "
        "clarifying questions, an assumed-scope refined goal, a part list and "
        "ready-to-paste query_planner / answer_outline params. No I/O, no network."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧭",
    "parameters": [
        {"name": "op", "type": "string", "description": "scope|clear (default scope).", "required": False, "default": "scope", "enum": ["scope", "clear"]},
        {"name": "question", "type": "string", "description": "Raw user question to scope (op=scope).", "required": False},
        {"name": "context", "type": "string", "description": "Optional one-line domain/context hint used only to sharpen cue reasons.", "required": False, "default": ""},
        {"name": "assumed_scope", "type": "object", "description": "Object or JSON string {time?,place?,population?,metric?,basis?} resolving flagged ambiguities (e.g. metric='cost', time='last 12 months').", "required": False},
        {"name": "clarify", "type": "boolean", "description": "Emit clarifying_questions (default true).", "required": False, "default": True},
        {"name": "max_chars", "type": "integer", "description": "Per question/field char cap (1-1000).", "required": False, "default": 500},
        {"name": "max_rows", "type": "integer", "description": "Max ambiguity/part/clarifying rows (1-30).", "required": False, "default": 12},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a question was scoped (a flagged question is a valid finding).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "question", "type": "string", "description": "Capped raw question.", "required": False},
        {"name": "ambiguities", "type": "list", "description": "Capped [{cue,kind,severity,reason}] rows still open after assumptions.", "required": False},
        {"name": "parts", "type": "list", "description": "Capped [{id,text}] sub-questions (one when single-intent).", "required": False},
        {"name": "clarifying_questions", "type": "list", "description": "Capped ready-to-ask questions, one per open ambiguity (op=clarify).", "required": False},
        {"name": "refined_goal", "type": "string", "description": "Capped question + explicit assumptions + [scope TBD: dim] markers for unresolved dims.", "required": False},
        {"name": "assumptions", "type": "list", "description": "Capped 'Assumed <dim>: <value>' rows supplied via assumed_scope.", "required": False},
        {"name": "uncovered", "type": "list", "description": "Scope dimensions still open after assumptions.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when no research-blocking ambiguity remains (multi-part is structural, non-blocking).", "required": True},
        {"name": "query_params", "type": "string", "description": "Capped JSON array of ready-to-paste query_planner params: set_goal on refined_goal, then add_query on the first part.", "required": False},
        {"name": "outline_params", "type": "string", "description": "Capped ready-to-paste answer_outline init params with one section per part.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when chars/rows were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty question, malformed assumed_scope JSON or invalid op.", "required": False},
    ],
    "config_schema": [
        {"name": "max_chars", "type": "integer", "label": "Max Field Chars", "description": "Per question/field char cap (1-1000).", "required": False, "default": 500},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max ambiguity/part/clarifying rows (1-30).", "required": False, "default": 12},
        {"name": "clarify", "type": "boolean", "label": "Clarify", "description": "Emit clarifying questions.", "required": False, "default": True},
    ],
}
```

## Handler plan (`handler.py`)
- Class `QuestionIntakeHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no I/O, no network.
- **State:** the last scope result is echoed into this app's own tab via
  `_update_tabs` under the same `_tab_label` (the `query_planner` /
  `answer_outline` pattern); `op=clear` resets. Per-agent, per-tab — no shared
  mutable state, no new `#115` module-global. Harness keys trusted (#107); caps
  via `ctx.get_app_config` with an in-action fallback.
- **Input:** require a non-empty `question` for `op=scope`; char-cap it and
  `context`; decode `assumed_scope` from an object or JSON string and cap every
  value. Malformed JSON or a non-object scope → clean `success=False`, state
  unchanged. `op=clear` → empty result.
- **Cue detection (fixed tables, word-boundary, case-insensitive):**
  - `VAGUE_METRIC` = best/good/great/fast/faster/cheap/cheaper/strong/secure/
    reliable/modern/major/significant/leading/top/popular/easy → `kind=
    "vague_metric"`, severity `high`, reason "no comparison dimension defined".
  - `RELATIVE_TIME` = recent/latest/currently/now/today/this year/still/
    nowadays; if the question has no explicit 4-digit year, ISO date or
    `last/next N days|weeks|months|years` → `kind="missing_scope"`, field
    `time`, reason "relative time cue with no explicit window".
  - `PLACE` = here/locally/nearby/in the area → `kind="missing_scope"`, field
    `place`.
  - `BREADTH` = all/every/any/everyone/always/never → `kind="overbreadth"`,
    field `population`, reason "universal breadth with no population bound".
  - `DEIXIS` = it/they/this/that/these/those/the new one/above/mentioned →
    `kind="ambiguous_reference"`, reason "reference has no antecedent in the
    question".
  - `MULTI_INTENT` = more than one `?`, or `;`, or ` and also ` / ` as well as `,
    or ≥2 coordinating ` and ` clauses → `kind="multi_part"`, severity `low`
    (structural, never research-blocking); drives `parts`.
  - Each row carries the matched cue, kind, severity and reason; rows are
    capped at `max_rows` and char-capped, `truncated` set when a cap bites.
- **Resolution:** for each flagged field in `assumed_scope` whose value is
  non-empty, drop the matching `missing_scope`/`vague_metric`/`overbreadth` row
  (metric→vague_metric, time/place→missing_scope, population→overbreadth) and
  append `Assumed <field>: <value>` to `assumptions`. Deixis is resolved only by
  an explicit `basis` value. `uncovered` = sorted distinct dims still open.
  `ready = no blocking rows remain` (`multi_part` excluded). `success=True`
  even with open rows (gaps are data, not errors).
- **Refined goal & parts:** `refined_goal` = capped(question + " Assumptions: " +
  assumptions + " [scope TBD: <dim>]" per uncovered dim). Build `parts` by
  splitting on `?`, `;`, ` and also ` and ` as well as ` (fallback: one part),
  cap to `max_rows`, id them `p1..pn`, char-cap each.
- **Clarifying questions:** when `clarify=true`, one deterministic template per
  open row — vague_metric → "By '<cue>', which metric should be used (e.g.
  speed, cost, accuracy)?", missing_scope/time → "What time window should
  '<cue>' cover?", place → "Which location/region?", overbreadth → "Should
  '<cue>' mean literally all, or a named subset?", ambiguous_reference →
  "What does '<cue>' refer to?", multi_part → "Answer the parts independently
  or prioritise one?". Capped.
- **Ready-to-paste hand-offs:** `query_params` = capped JSON array
  `[{"op":"set_goal","goal":<refined_goal>},{"op":"add_query","query":<part1>}]`;
  `outline_params` = capped `{"op":"init","title":<first 60 chars>,
  "question":<refined_goal>,"sections":[{"id":<part id>,
  "title":<part text>,"question":<part text>}]}` — the exact shapes
  `query_planner` and `answer_outline` already accept.
- **generate_interface:** `interface.build_interface` — header
  `[question_intake] (label)`, `Ready: <bool>  Ambiguities: <n>  Parts: <n>`,
  capped `! <kind>/<field> '<cue>' — <reason>` rows, capped clarifying-question
  lines, `Goal: <refined_goal>` and a `Next:` hint; ~50 lines via
  `output.truncate_lines`. Empty hint:
  `execute with {"op":"scope","question":"What is the best framework and why?"}`.
- **get_action_summary:** `question_intake: <op> -> ready=<bool> ambiguities=<n> parts=<n>`.
- **Safety:** deterministic, offline, stdlib only; no network/filesystem/shell
  I/O, no writes to other tabs, no secrets; bounded chars/rows. Never executes
  a query or authors an answer itself — the agent/human pastes the hand-offs
  after review. No new shared helper.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `question_intake`,
   `query_planner`, `answer_outline`.
2. `{"open_app":"question_intake","params":{}}` → READ header + "scope" hint.
3. `{"command":"execute","app_id":"question_intake","action":{"op":"scope","question":"What is the best framework here recently, and also how does it compare to X?"}}`
   → READ multiple `ambiguities` rows (vague_metric 'best', missing_scope/time
   'recently', missing_scope/place 'here', multi_part), `Parts: 2`, the paired
   clarifying questions, `Ready: no`, and a `refined_goal` carrying
   `[scope TBD: ...]` markers.
4. Re-run with `assumed_scope={"metric":"throughput","time":"last 12 months","place":"EU"}` →
   READ those rows gone, `Assumed metric/time/place` lines, `Ready: yes` (only
   the non-blocking multi_part row remains), and the clarifying list trimmed to
   the deixis/multi-part items.
5. Paste `query_params` into `query_planner` (`set_goal` then `add_query`) →
   READ the refined goal registered and the first part queued; paste
   `outline_params` into `answer_outline` (`init`) → READ two sections, one per
   part.
6. Deixis path: `{"question":"It is fast — is they reliable?"}` → READ an
   `ambiguous_reference` row and its "What does 'it' refer to?" question;
   supplying `assumed_scope={"basis":"the Rust rewrite"}` → READ it resolved.
7. `clarify=false` → READ an empty `clarifying_questions` list with the same
   `ambiguities` and `ready`; a single clean question → READ `Parts: 1`,
   `Ready: yes`, no rows.
8. Error paths: empty `question`, malformed `assumed_scope` JSON string,
   `{"op":"nope"}` → each READ a clean `success=False`; `{"max_rows":1,
   "max_chars":5}` → READ `truncated=true`.
9. `{"op":"clear"}` → READ empty; `{"list_tabs":true}` → confirm a single intake
   tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **net**
Rationale: it is the research loop's missing front edge and consumes no external
data — pure offline stdlib, tab-state, no I/O, no new shared helper. Queue rank:
**first in the net queue** — net is fully built/idle (last build
`answer_outline`, run 68) and every downstream tool faithfully amplifies a
mis-scoped question: `query_planner` assumes a fixed goal, `answer_review`
checks coverage against the agent's own captured goal, and
`temporal_audit`/`generality_audit` can only flag symptoms. This cheap gate asks
"what do you mean / what scope will we assume" once, in human-observable form,
and hands both interpretation and structure to existing apps rather than
re-deriving them every turn (VISION.md lens #3). It does not overlap
`query_planner` (decompose a given goal), `answer_outline` (structure a known
question), `scope_guard` (diff membership) or `generality_audit` (claim scope
vs. evidence).
