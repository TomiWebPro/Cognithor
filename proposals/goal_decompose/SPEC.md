# Proposal: `goal_decompose` (mem)

Status: accepted by gate (2026-11-18) — built by dept/mem (commit 10c45a8) and merged to main by gate (2026-11-18, merge f9bd4f8); live in `apps/goal_decompose/`, checked off in `BATCH-QUEUE.md` and listed in README (117 apps). mem-check #7045 PASS verified manifest/handler + open→execute→READ context; gate's post-merge `python3 tests/sim_observe.py` (exit 0, all manifests OK, 117-app catalog incl. goal_decompose; open=opened success=True subgoals=3 criteria=3 gaps=['g2'], numeric count_at_least=5 ready=True, tab shows Sub-goals/Criteria/Gaps) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)

The compose loop can select apps (`capability_match`), author and store a recipe
(`recipe_book`, `recipe_capture`), validate/order/ rehearse it (`plan_validate`,
`step_orderer`, `plan_dryrun`), track tasks (`task_board`), and finally **verify
a goal** (`goal_gate`). But nothing turns a free-text goal into the sub-goals and
acceptance criteria those verifiers need. Concretely:

1. **Acceptance criteria are improvised each turn.** `goal_gate.set` demands an
   explicit `{id, text, criteria:[...]}` with a `check:{source, field, op,
   value}` per criterion; `task_board.add` demands one task at a time. With the
   context rebuilt every turn, the agent rewrites both by hand, inconsistently
   — a small local model just runs `workflow` and calls it done (VISION.md lens
   #3). There is no deterministic "goal → criteria + tasks" producer.
2. **The wrong thing gets verified.** `goal_gate` will faithfully score whatever
   criteria it is handed, so an incomplete or vague criterion set ("answer
   looks good") yields `done=true` on a partial result. `question_intake`
   decomposes a *research question* into sub-questions, not a *compose goal*
   into measurable checks; `capability_match` maps a goal to apps, not to
   acceptance conditions. Nothing checks that every sub-goal has a measure.
3. **No human-inspectable decomposition.** A person stepping into the simulator
   sees a goal string and a finished run, but no "sub-goals → criterion →
   `goal_gate` check" table showing which sub-goals are unmeasurable — the
   human-drivability rule fails exactly where the success criteria are set.

`goal_decompose` is a per-agent, tab-state **goal→criteria compiler** for the
compose loop: `decompose` a capped free-text goal into ordered sub-goals using
fixed syntactic cues (ordered/bulleted lists, "and"/"then"/"after", semicolons)
and an intent-verb table (fetch/list → `non_empty`/`count_at_least`, compare →
`exists`/`eq`, compute → `gt`/`eq`, verify → `contains`, save → `exists`), emit
capped criteria in `goal_gate.check` vocabulary, a `ready` flag (every sub-goal
has ≥1 criterion), capped `gaps` for unmeasurable sub-goals, and ready-to-paste
`goal_gate.set` + `task_board.add` params. `list`/`clear` manage state. Stdlib
`json`/`re`, tab-state, no I/O, no new shared helper. Distinct from
`question_intake` (research question spec, no acceptance criteria),
`capability_match` (goal→apps, not goal→measures), `goal_gate` (verifies given
criteria, does not author them), `task_board` (stores tasks, does not derive
them), `plan_validate` (validates a step list) and `change_scorecard` (aggregates
finished gate flags).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "goal_decompose",
    "name": "Goal Decompose",
    "description": (
        "Compose-loop goal-to-criteria compiler: decompose a free-text goal into "
        "ordered sub-goals and measurable acceptance criteria in goal_gate check "
        "vocabulary, flag unmeasurable sub-goals, and emit ready-to-paste "
        "goal_gate.set and task_board.add params. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧭",
    "parameters": [
        {"name": "op", "type": "string", "description": "decompose|list|clear (default decompose).", "required": False, "default": "decompose", "enum": ["decompose", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Decomposition name for decompose/list; default 'default'.", "required": False, "default": "default"},
        {"name": "goal", "type": "string", "description": "Free-text compose goal for op=decompose (≤1200 chars).", "required": False, "default": ""},
        {"name": "context_json", "type": "string", "description": "Optional {scope?, constraints?, must_apps?, forbid_apps?, as_of?} refinement map.", "required": False, "default": "{}"},
        {"name": "criteria_style", "type": "string", "description": "auto|strict|loose. strict keeps only measurable criteria; loose keeps TODO criteria with value='<TODO>' (default auto).", "required": False, "default": "auto", "enum": ["auto", "strict", "loose"]},
        {"name": "max_subgoals", "type": "integer", "description": "Max sub-goals emitted (1-12, default 6).", "required": False, "default": 6},
        {"name": "max_criteria", "type": "integer", "description": "Max criteria emitted (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per text/rationale/hint char cap (1-500, default 240).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the goal was decomposed (unmeasurable gaps are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Decomposition name used/affected.", "required": False},
        {"name": "subgoals", "type": "list", "description": "Capped [{id,text,depends_on?,app_hint?,intent}] rows in goal order.", "required": False},
        {"name": "criteria", "type": "list", "description": "Capped [{id,subgoal,label,check:{source,field?,op,value?},rationale,measurable}] rows — goal_gate.check shape.", "required": False},
        {"name": "goal_set_params", "type": "string", "description": "Ready-to-paste goal_gate.set params: {op:'set', goal:{id,text,criteria:[...]}}.", "required": False},
        {"name": "task_add_params", "type": "string", "description": "Ready-to-paste task_board.add param string per sub-goal ({op:'add',task:...}), one per line.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when criteria_count>0 and every sub-goal has >=1 measurable criterion.", "required": True},
        {"name": "gaps", "type": "list", "description": "Capped [{subgoal,reason,hint}] rows for sub-goals with no measurable criterion.", "required": False},
        {"name": "counts", "type": "object", "description": "{subgoals,criteria,measurable,unmeasurable} counts.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when goal/sub-goals/criteria/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty goal, malformed context_json, bad op/style/caps.", "required": False},
    ],
    "config_schema": [
        {"name": "criteria_style", "type": "string", "label": "Criteria Style", "description": "auto|strict|loose handling of unmeasurable criteria.", "required": False, "default": "auto"},
        {"name": "max_subgoals", "type": "integer", "label": "Max Sub-goals", "description": "Max sub-goals emitted (1-12).", "required": False, "default": 6},
        {"name": "max_criteria", "type": "integer", "label": "Max Criteria", "description": "Max criteria emitted (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/rationale char cap (1-500).", "required": False, "default": 240},
    ],
}
```

## Handler plan (`handler.py`)

- Class `GoalDecomposeHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no file/shell/network
  I/O, no execution — it only *compiles text into params*.
- **State:** named decompositions + last report live in this app's own tab via
  `_update_tabs` (tab-authoritative — no new module global, no #115 instance);
  `op=list` re-reads via the injected context, `op=clear` resets. Harness keys
  trusted; caps via `ctx.get_app_config` (`_app_config_from`) with in-action
  fallback.
- **Sub-goal extraction (deterministic):** split the capped goal on ordered /
  bulleted markers (`1.`, `-`, `•`), semicolons and the connectors `then`,
  `after that`, `and finally`, `and` (outside quotes), keeping order; cap at
  `max_subgoals`. Each piece is one sub-goal `{id:'g<n>', text, depends_on:
  previous id, intent}`. `intent` = first matching verb from a fixed table
  (`fetch|get|read|search` → fetch, `list|enumerate` → list, `compare|diff` →
  compare, `compute|calculate|count` → compute, `verify|check|ensure` → verify,
  `save|store|write` → save, else `unknown`). An optional `context_json` can
  supply explicit `subgoals` (list of strings) that wins over splitting — the
  human can always steer the compiler.
- **Criterion templates (fixed, never invents numbers):** fetch/list →
  `check:{source:'<goal>', field:'items', op:'count_at_least', value:1}` for
  fetch and `non_empty` for list; compare → `{op:'exists', field:'verdict'}`
  plus `{op:'eq', field:'verdict', value:'<expected>'}` only when the text names
  a verdict word (`supported`/`contradicted`); compute → `{op:'gt', field:'value',
  value:'<TODO>'}`; verify → `{op:'contains', field:'text', value:'<TODO>'}`;
  save → `{op:'exists', field:'path'}`. A `<TODO>` value marks the criterion
  unmeasurable and adds a `gap` ("no numeric/expected value in goal — supply
  it"). `criteria_style=strict` drops unmeasurable criteria;
  `criteria_style=loose` keeps all with a `<TODO>` placeholder; `auto` keeps
  them flagged. No invented thresholds; no fabricated sources.
- **Flags + hand-offs:** `counts` per criterion class; `ready = criteria_count>0
  and counts.unmeasurable==0 and every sub-goal has a criterion`; `gaps` are
  capped with fixed reasons. `goal_set_params` is a pasted `goal_gate.set`
  payload (`{op:'set', goal:{id:<name>, text:<goal>, criteria:[...]}}`);
  `task_add_params` is one `{op:'add', task:'<subgoal text>'}` line per sub-goal
  (ready to paste into `task_board.add`). A gap is a valid `success=True`
  observation (observe, don't assert).
- **generate_interface:** `interface.build_interface` — header
  `[goal_decompose] (label)`, line `Goal: <text>` (capped), line
  `Sub-goals: <n>  Criteria: <c>  Measurable: <m>  Ready: <bool>`, capped
  `<id> <text> → <op>(<field>) [<check id>]` rows, capped `Gaps:`/`Next:` lines
  via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"goal":"fetch sources, compare claims, then draft an answer"}`.
- **get_action_summary:** `goal_decompose: <op> -> subgoals=<n> criteria=<c> ready=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded goal/sub-goals/
  criteria/chars; never mutates or runs another app. No new shared helper
  (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `goal_decompose`,
   `goal_gate`, `task_board`.
2. `{"open_app":"goal_decompose","params":{}}` → READ header + "goal" hint.
3. `decompose` goal "fetch three sources, compare the claims, then save a
   report" → READ `subgoals` (g1 fetch / g2 compare / g3 save with `depends_on`
   chain), `criteria` in `goal_gate.check` shape, `counts`, `ready`, `gaps`
   (g2 compare lacks an expected verdict; g3 save is measurable via `exists`),
   `goal_set_params`, `task_add_params`.
4. Paste `goal_set_params` into `goal_gate.set` → READ accepted goal + criteria
   count; paste each `task_add_params` line into `task_board.add` → READ the
   tasks appear in order with the next-step text.
5. Goal with an explicit numeric ("count at least 5 sources") → READ a
   measurable `count_at_least` criterion with `value=5` and no gap for it.
6. `criteria_style=strict` → READ unmeasurable criteria dropped and `ready`
   recomputed; `criteria_style=loose` → READ `value:'<TODO>'` placeholders kept.
7. `context_json={"subgoals":["compare A and B","verify the total is 7"]}` →
   READ the explicit sub-goals winning over free-text splitting and the derived
   `contains`/`gt` criteria (value `<TODO>` unless named).
8. Edge/error: empty goal, malformed `context_json`, bad `op`/`criteria_style`,
   goal longer than cap → each READ a clean `success=False` or `truncated=true`;
   `max_subgoals=1`, `max_criteria=1`, `max_chars=5` → READ `truncated=true`.
9. `op=list` → READ the last decomposition re-read from the tab; single tab;
   `op=clear` → READ empty; `{"close_tab":"<id>"}` → close it.

## Owning dept: **mem**

Rationale: it is a cross-turn planning/cognition app beside `task_board` — it
authors the checklist items `task_board` stores and the criteria `goal_gate`
verifies, and it is the producer the mem-owned agent_mail/agent_chat channels
carry between agents. Stdlib, tab-state, no I/O, no execution, no new shared
helper, emits params only. Queue rank: **first in the mem queue** — mem owns the
plan (`task_board`) but nothing populates it, and the compose stack's final
verifier (`goal_gate`, media-owned) faithfully scores whatever criteria it is
handed, so an agent that writes vague criteria gets `done=true` on a partial
result. This cheap compiler is the precondition both apps lack. It does not
overlap `question_intake` (research sub-questions), `capability_match`
(goal→apps), `goal_gate` (verifies, never authors), `task_board` (stores, never
derives), `plan_validate` (step-list shape) or `change_scorecard` (finished gate
flags). Proposed by ideate 2026-11-18.
