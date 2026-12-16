# Cognithor Agent Harness

## Technical Report: Architecture, Evidence and Competitive Position

**Version:** 1.0
**Date:** 2026-12-16
**Subject:** Cognithor backend, `C:\Users\Tomi\Cognithor` (independent re-implementation)
**Method:** static code analysis by five parallel analyst agents, live agentic evaluation against the running API server with `opencode-go::subq-savant-1.4-free`, and the project's own test corpus.
**Audience:** investors and technical diligence.

> **Evidence labels**
> **[M]** measured in this session · **[C]** verified by reading code (file:line) · **[P]** projection or inference · **[T]** third-party public claim, not independently verified.
>
> This report analyses *this repository* (an independent re-implementation). Public claims about the original Cognithor project are not relied upon here.

---

## 0. Executive summary

Cognithor is not another "chat with tools" wrapper. It is a **world-model harness**: the model never sees a growing conversation transcript. On every turn it sees a freshly rendered picture of a world of stateful apps and tabs, plus a bounded, content-first projection of its own recent actions. Tools are long-lived objects with state, not stateless function calls. Context is an explicitly budgeted resource, not an accident of history length.

The thesis: as models get stronger, the bottleneck moves from *model capability* to *harness information management* - what the model can see, what persists between turns, what is irreversibly lost, and what can be verified without the model in the loop. Cognithor attacks that bottleneck directly, and it is model-agnostic by construction.

**Measured in this session**

| Metric | Value | Evidence |
| --- | --- | --- |
| Python code | 131,892 lines across 908 files | [M] |
| Apps | 74 | [M] |
| Test functions / collected cases | 2,071 / 2,786 in 605 test files | [M] |
| Simulator-vs-runner parity tests | 337 | [M] |
| File-edit agentic task (`swe-fix-calc`) | PASS, 6 turns, 31 s | [M] |
| 9 remaining agentic families, first run | 6 PASS, 3 FAIL | [M] |
| Rerun of those 3 | 2 PASS (security, large-context), 1 FAIL (planning, again) | [M] |
| Working tree for this session's fixes | 45 files, +639/−320 | [M] |

**What is commodity:** model-agnosticism, self-hosting, at-rest encryption. opencode, Aider and OpenHands already offer those.

**What is structural:** persistent tool state (tabs), bounded projection instead of a transcript, context governance, and simulator/runner parity as a testable contract.

**The central falsifiable question** for diligence: does bounded projection plus persistent tool state produce measurably better **long-horizon task completion per dollar** than a cached transcript? This report states the evidence we have and the experiments that would settle it.

---

## 1. Scope, method and evidence standard

**In scope**

- The agent loop and command pipeline (`core/agent/`).
- The app/tab world model (`core/app/`, `apps/`, `apps_service/`).
- Past-action storage and projection (`core/past_action/`).
- Context budgeting and long-horizon mechanics.
- The simulator (`sim_agent_service/`).
- Security and data model (`api_service/`, `secure_db_service/`).
- The test corpus and CI.
- Live agentic behaviour against a running deployment.

**Out of scope**

- The frontend (separate repository).
- Official benchmark harnesses (SWE-bench, GAIA, τ-bench, AgentBench): the agentic suite is *inspired* by them but is not the official harness. See §5.7.
- Third-party model quality; this report evaluates the harness, and the model is treated as a variable.

**Method**

1. Five parallel analyst agents performed read-only source analysis, each on a separate axis (architecture, tests, competitive landscape, security, long-horizon mechanics).
2. Two live test campaigns were run against the API server on `127.0.0.1:4464`: the 10-family agentic suite with `opencode-go::subq-savant-1.4-free`, and the full parity suite.
3. Claims were checked against the code and against the runs. Anything not measured or verified in code is labelled [P] or [T].

**Counting caveat.** A raw grep finds 2,084 `def test_` lines; 13 of those are fixture *strings* inside `tests/sim_observe.py`, so the true function count is 2,071. Pytest collects 2,786 cases after parametrization.

---

## 2. The problem: why transcript harnesses plateau

Every mainstream coding agent - opencode, Claude Code, Codex CLI, Cursor, Aider - shares one core design: the **chat transcript is the state**. The model's memory is the message list; tool calls are stateless JSON functions; results are appended as messages; when the window fills, the harness compacts the transcript lossily.

That design is simple, cache-friendly and well matched to how models were trained. It also produces a characteristic failure set at long horizons:

1. **Compaction cliffs.** Auto-compaction is lossy and irreversible: a summary replaces raw tool output, and the detail needed later is gone. Every harness handles this differently, and none handles it losslessly.
2. **Stateless tools.** A tool call cannot carry state across turns. Sessions (shell, editor) are the only escape hatch, so state ends up smeared across transcripts and ad-hoc session objects.
3. **Context is accidental.** The window is one number. There is no per-tool budget, no visibility into what is using it, and no way for the agent to see its own budget as first-class state.
4. **Replay cost grows with history.** Prompt cost is O(conversation), mitigated only by prefix caching.
5. **Untestable behaviour.** The loop is welded to provider streaming, so deterministic regression tests of "what would the agent see" are hard; harnesses test parsers and helpers, not behaviour.

Cognithor's design is a direct answer to each of these, and §3 documents the mechanism with file evidence.

---

## 3. Architecture

### 3.1 The loop: goal → world render → model → commands → tabs → past actions

A goal enters through `POST /agents/{agent_id}/runs` (`api_service/routers/agents_router.py:276-303`). The router clamps the goal to 4,000 chars, the system prompt to 2,000, `max_turns` to 1-60 (default 6) and timeout to 1-1,800 s (`api_service/agent_runs.py:31-38`; `api_service/routers/agents_router.py:203-230`). The goal is recorded as a `user` past action and injected as leading text, because past-action rendering can truncate it (`api_service/routers/agents_router.py:251-261`; `core/agent/runner.py:666-675`; `core/past_action/past_actions.py:22`).

Each turn calls `run()` (`core/agent/runner.py:197-491`):

1. Advance note lifetimes (`core/agent/runner.py:253-255`).
2. Rebuild the tab world from the database (`core/agent/runner.py:171-195, 256`; `core/app/app_manager.py:1350-1491`).
3. Prepend a fresh-alarm banner if alarms are due (`core/agent/runner.py:250-263`).
4. Assemble exactly **one** user message: `system_prompt + identity line + context` (`core/agent/runner.py:281-290`).
5. Call the provider and parse the reply's commands (§3.2).
6. Execute commands against tabs, record results, trim history, check guards.

There is no assistant history, no tool messages and no system role in the request: one freshly rendered user message per turn (`core/agent/runner.py:285-290, 310-317`). `agent.md:20` states the invariant: *"Never append to history; render live state."*

### 3.2 Commands are text-parsed JSON, not provider-native tool calls

The model replies in free text; any brace-delimited JSON object containing a `command` field is executed (`core/agent/runner.py:767-960`; `agent.md:21`). This is why the harness works with arbitrary OpenAI-compatible providers and local models: it depends only on text generation, not on vendor-specific tool-call protocols.

The parser is a shared contract (`core/agent/command_input.py`):

- Brace/string state machine that tolerates prose around blocks (`core/agent/command_input.py:189-236`).
- Bare-key repair: `{command: "wait"}` → `{"command": "wait"}` (`core/agent/command_input.py:95-129`).
- Stray-backslash repair, so Windows paths like `C:\Users\...` emitted inside JSON strings are no longer silently dropped (`core/agent/command_input.py:132-186`) - a fix made this session.
- Alias normalization (`open_app → open`, `close_tab → close`) and shortcut-key expansion (`core/agent/command_input.py:33-55, 239-258`).
- Whole-input JSON arrays are batches; scalars become bounded error rows (`core/agent/runner.py:839-864`; `core/agent/command_input.py:573-581`).
- Unknown command names are consumed and reported (`core/agent/runner.py:907-919`; `core/agent/command_input.py:559-570`).
- Model-supplied harness keys (`agent_id`, `_tab_label`, `_app_config`, any `_*`) are stripped before the harness stamps trusted values (`core/agent/command_input.py:397-418`; `core/agent/runner.py:1544-1546, 1742-1748`).
- If the reply uses an XML/DSML/function-call dialect and dispatched nothing, up to two corrective hints are fed back (`core/agent/runner.py:72-85, 537-538, 631-640`).

### 3.3 Apps and tabs: tools as persistent objects

An app is a directory `apps/<id>/` with `manifest.py` and `handler.py`, auto-discovered at startup and registered per agent (`agent.md:25`; `apps_service/database.py:227-306`; `core/app/app_manager.py:588-645`). Handlers subclass `AppHandler` and implement `generate_interface(params, tab_label)`, `execute(params)` and optionally `get_action_summary(params, result)` (`core/app/app_manager.py:511-534`).

A **tab** is a row in `agent_open_apps` (`core/app/app_manager.py:647-665`):

| Property | Value | Evidence |
| --- | --- | --- |
| Tab id | 6-char CSPRNG | `core/app/app_manager.py:150-153` |
| Scope | owning `agent_id`, `app_id`, `tab_label`, JSON `params`, cached interface, timestamps | `core/app/app_manager.py:647-665` |
| Open | validates app, rejects duplicate (app,label), caps ephemeral tabs | `core/app/app_manager.py:764-888` |
| Params | sanitized, trusted `agent_id` stamped, 1 MB cap | `core/app/app_manager.py:845-851` |
| Execute | handler runs, then `process_tab_operations` applies `_open_tabs`/`_update_tabs` | `core/agent/runner.py:1530-1705`; `core/app/app_manager.py:1099-1192` |
| Close | agent-scoped; persistent tabs cannot be closed | `core/app/app_manager.py:890-919` |

Six system tabs are ensured every turn: `__list_apps__`, `__past_actions__`, `__context_window__`, `__notes__`, `__diary__`, `__time__` (`core/app/app_manager.py:978, 980-1097`).

**Results re-enter the model through two channels, both on the next turn:**

- **Tab params**: apps return `_update_tabs` with a compact result; `update_tab_params` merges it, `refresh_interface` regenerates the tab text, and `get_agent_context` joins all tab interfaces into the next prompt (`core/app/app_manager.py:1574-1633, 1194-1263, 1350-1491`; `apps/read_from_file/handler.py:280-286`).
- **Past actions**: the runner records a compact JSON row plus optional summary, rendered by `__past_actions__` on later turns (`core/agent/runner.py:1674-1699`; `core/past_action/past_actions.py:220-278`).

In-turn command results go to the API caller (`core/agent/runner.py:472-490`) but are never appended to a model transcript. The loop docstring states the next turn rebuilds from live tabs and compact past actions, *"never a replayed transcript"* (`core/agent/runner.py:506-512`).

### 3.4 Past actions: bounded, content-first projection

Storage is the `past_actions` table: agent, role, content, app_id, summary, created_at, bot_timestamp (`core/past_action/past_actions.py:59-80`). The per-turn projection selects, in SQL:

```sql
substr(COALESCE(NULLIF(content,''), summary, ''), 1, 4001)
```

Content wins; the summary is only a fallback for empty content (`core/past_action/past_actions.py:144-153`). Rows are ordered `created_at DESC, id DESC`, limited to `max_count`, then reversed (`core/past_action/past_actions.py:149-153`). Rendering caps each line at `MAX_DISPLAY_CHARS = 4000` and collapses consecutive identical lines into `(xN)` (`core/past_action/past_actions.py:15, 22, 250-272`).

`trim_actions` deletes the oldest rows beyond the cap after every turn (`core/past_action/past_actions.py:110-125`; `core/agent/runner.py:386`). `max_past_actions` is clamped to 3-200 (default 15) and can be changed mid-run by the model when allowed (`core/agent/command_input.py:449-478`; `core/agent/runner.py:962-1000`).

**Why it matters:** the model's memory is a *windowed projection of structured records*, not an ever-growing prompt. Cost per turn is O(current world), not O(conversation).

### 3.5 Context as a governed resource

| Budget | Value | Evidence |
| --- | --- | --- |
| Assembled context | `min(1,000,000 chars, context_window × 4)` | `core/app/app_manager.py:67, 1402-1408` |
| Overflow policy | compact largest non-persistent tab bodies first, then hide whole tabs with markers; stored records untouched | `core/app/context_render.py:64-118` |
| Ephemeral tabs per agent | 200 | `core/app/app_manager.py:89, 817-831` |
| Open params | 1 MB | `core/app/app_manager.py:95, 848-851` |
| Tab label | 120 chars | `core/app/app_manager.py:77, 98-112` |
| Note tabs per context | 50 | `core/app/context_render.py:12` |
| Self-observability | `__context_window__` tab shows used/max; used is a fixed point over up to six passes using tiktoken cl100k or `len//4` | `core/app/app_manager.py:40-56, 1418-1489`; `core/context_window/handler.py:25-48` |

The agent can *see its own budget* as world state. That is rare among harnesses.

### 3.6 Memory objects with lifetimes

- **Notes**: lifetime defaults to 10 interactions, ceiling 1,000; expired notes are deleted and their tabs closed (`core/notes/notes_handler.py:36, 93, 321-395`).
- **Diary**: append-only, rendered as a bounded tail (`core/diary/diary_handler.py:12-13`).
- **Alarms**: fire into the next turn's banner and can wake the agent on their own budget (`api_service/agent_runs.py:115-168`).

Memory is *managed*, not accumulated: it ages out by interaction count rather than growing without bound.

### 3.7 Loop guards and the status machine

`run_loop(max_turns=6, max_seconds=120, max_total_tokens=None, max_consecutive_failures=3, should_cancel=...)` (`core/agent/runner.py:493-505`):

- **Exact-repeat stall**: identical command-result signature on three consecutive turns ends the run as `stalled` (`core/agent/runner.py:596-610`).
- **Soft repeat**: same app target repeated 3× emits a hint, 5× ends `stalled` (`core/agent/runner.py:620-624, 696-719`).
- **Wrap-up hint** two turns before the end (`core/agent/runner.py:626-629`).
- **Protocol repair** bounded to two hints (`core/agent/runner.py:631-640`).
- **Statuses**: `max_turns`, `cancelled`, `timeout`, `stalled`, `completed`, `empty_response`, `budget`, plus failure re-raise after three consecutive LLM errors (`core/agent/runner.py:531-645`).

These guards are what make a long-horizon loop *honest*: a run that stops making progress ends with a truthful status instead of burning the budget silently.

### 3.8 Simulator/runner parity as a contract

`sim_agent_service/simulator.py` is a human REPL that dispatches the same command vocabulary against the same services (`sim_agent_service/simulator.py:405-419, 1178-1454`). It is not an LLM mock: it mirrors production world-state semantics so a human - or a test - can step through exactly what an agent's commands would do. Both paths import the same contract module (`core/agent/command_input.py:1-19`), and `agent.md:35-39` makes parity binding: `_dispatch` must accept exactly what `AgentRunner` accepts, both must funnel through `process_tab_operations`, and drift is a **P0 bug**.

The payoff is a deterministic, model-free oracle for context coherence and command semantics - the foundation of the parity test suite (§5.2).

### 3.9 Structural differentiators vs a chat+tool-call harness

| # | Differentiator | Evidence |
| --- | --- | --- |
| 1 | No conversation transcript: one freshly rendered user message per turn | `core/agent/runner.py:285-290`; `agent.md:20` |
| 2 | Commands are text-parsed JSON, not provider-native tool calls | `core/agent/runner.py:767-960`; `core/agent/command_input.py:189-236` |
| 3 | Tools are stateful apps with tabs, params and persistent interfaces | `core/app/app_manager.py:647-665, 764-888` |
| 4 | Tool output returns through the tab world and a rolling past-action log, not tool messages | `core/agent/runner.py:1674-1699`; `core/past_action/past_actions.py:144-153` |
| 5 | Memory is bounded and projected, not accumulated | `core/past_action/past_actions.py:110-125`; `core/app/app_manager.py:1402-1408` |
| 6 | The harness owns an explicit bounded loop with stall/repeat/repair guards and a status machine | `core/agent/runner.py:493-664` |
| 7 | The context window is itself an app/tab the agent can see | `core/app/app_manager.py:1394-1489`; `core/context_window/handler.py:25-48` |
| 8 | Production and simulator form a dual-path contract enforced as P0 | `agent.md:35-39`; `core/agent/command_input.py:1-19` |

---

## 4. The competitive landscape

Nine harnesses were researched: opencode, Claude Code, OpenAI Codex CLI, Cursor, Aider, OpenHands, SWE-agent and LangGraph-based agents, compared to Cognithor. Details below are third-party public information as of December 2026 [T]; harnesses change monthly.

### 4.1 Comparison

| Harness | Context model | Tool model | State / memory | Hosting | Model lock-in |
| --- | --- | --- | --- | --- | --- |
| **opencode** | Chat transcript persisted in SQLite, reprojected each turn; compaction on overflow | Typed tool registry + plugins + MCP | SQLite sessions, git snapshots, subagent sessions, skills | Self-hosted local server with TUI/desktop/web/IDE clients | None (very broad provider catalog) |
| **Claude Code** | Transcript + CLAUDE.md + auto-memory + rules + skills; lossy auto-compaction | Built-in bash/file tools, MCP, hooks, subagents | CLAUDE.md/MEMORY.md on disk, per-agent memory dirs | Local CLI; enterprise via clouds | High (Claude models only) |
| **Codex CLI** | Transcript with LLM-summarised compaction; AGENTS.md | Shell/apply_patch/file tools, MCP | Local rollout history, config | Local CLI + cloud; Apache-2.0 | Low-medium (OpenAI default, configurable) |
| **Cursor** | Chat + rules + codebase index; summarisation when full | Editor-integrated tools, subagents, MCP | Codebase index, rules, cloud artifacts | Proprietary IDE/CLI; cloud agents | Mixed (many models; proprietary Composer) |
| **Aider** | Fixed prompt-chunk ordering, repo map, summarised history | Edit-format tools, shell, git | The git repo is the state | Local CLI, Apache-2.0 | None (LiteLLM) |
| **OpenHands** | Append-only typed event log; conversation is a projection | MCP + built-in tools inside a sandbox | Event-sourced conversations, Docker workspace | Self-hosted + cloud, MIT | None (LiteLLM) |
| **SWE-agent** | Bounded thought/action/observation trajectory | Purpose-built ACI: open window, search, edit with linter feedback | Trajectory logs, Docker environment | Research CLI | None (LiteLLM) |
| **LangGraph agents** | Typed graph state with reducers; messages are one channel | Arbitrary Python tools, MCP adapters | Checkpointers, cross-thread store, durable execution | Library / managed platform | None |
| **Cognithor** | Bounded content-first projection; 1M-char budget; per-app budgets | Apps with persistent tabs: open → execute → close | Encrypted local SQLite, world objects with lifetimes, audit trail | Self-hosted Python, local-first | None by design (`provider::model`, OpenAI-compatible) |

### 4.2 Where incumbents are genuinely ahead

Honesty is part of the report:

1. **Maturity and operational track record.** Incumbents have years of production hardening. Cognithor is 0.x.
2. **MCP ecosystem.** MCP is the de facto tool standard. A tab lifecycle does not map cleanly onto stateless MCP tool calls, so ecosystem compatibility needs an adapter or it fragments the app model.
3. **UX, distribution and enterprise surface** (IDE integration, SSO, admin controls, support).
4. **Prompt-caching economics.** Prefix caching gives incumbents large input-cost reductions because transcripts are append-only. A content-first projection that reorders or rewrites past actions can invalidate the prefix every turn - potentially a large multiplier on input cost at a 1M-token budget. This is the sharpest technical risk in the design, and it argues for a deterministic, append-mostly projection with stable prefixes.
5. **Benchmark evidence and model-harness co-design.** There is no published SWE-bench Verified result for this harness. Frontier vendors train models *with* their harness; Cognithor uses off-the-shelf models.

### 4.3 Structural advantages, ranked by defensibility

| Rank | Advantage | Why it is hard to copy | Honest limit |
| --- | --- | --- | --- |
| 1 | **Simulator/runner parity** | The loop must be decoupled from provider streaming; the accumulated differential-test corpus compounds | Quality asset, not a revenue moat; parity is only as good as the tests |
| 2 | **Persistent tool state (tabs)** | Incumbents' tool contract is the stateless JSON call; retrofitting touches interface, session schema, permissions and UI | The *idea* is cheap; the durable asset is the tab schema + apps built on it |
| 3 | **Bounded projection** | Incumbents' whole stack (UI, evals, compaction prompts, caching) is transcript-shaped | Compaction already captures much of the benefit |
| 4 | **Context governance** | Requires app-level state and a projection to budget against | Value unproven until per-app budgets bind in real workloads |
| 5 | **Local-first encrypted + audited + model-agnostic** | Conflicts with incumbents' business models (model margin, cloud control) | Not an advantage vs opencode, Aider, OpenHands, Codex - they already have it |

**The defensible core is the combination of #1-#3**: a world-model data model plus a differential-test discipline. Each alone is copyable; the trio plus the test corpus is an execution barrier.

### 4.4 What would falsify each advantage

| Claim | Falsifier |
| --- | --- |
| Tab state | A stock MCP server plus persistent shell reproduces state retention with no task-success loss; or tab state is lost on restart; or an A/B shows no solve-rate delta |
| Bounded projection | Long-horizon A/B shows critical facts are dropped that transcript+compaction retains; or cost per *solved* task is higher due to cache misses |
| Context governance | Per-app budgets never bind; or single-window + compaction matches solve rate at equal cost |
| Simulator parity | Same seed and action stream produce different world state; or the simulator covers only a subset of apps |
| Local/encrypted/agnostic | Key sits next to the DB; audit log is mutable; sandbox is the host process; or `provider::model` works with one provider only |

Also worth stating: *model-agnostic is not model-neutral*. Tool-call formatting, caching semantics and instruction-following vary materially across models.

---

## 5. What we have tested

### 5.1 Test corpus

**2,071 test functions in 605 test files; 2,786 collected cases** [M].

| Family | Files | Test functions |
| --- | --- | --- |
| Parity (core, `test_core_parity_*`) | 99 | 297 |
| Parity (all parity-named) | 109 | 337 |
| Baseline / characterization (`*_baseline.py`) | 175 | 641 |
| Smoke (`*smoke*`) | 237 | 629 |
| Other (unit / functional / regression) | 174 | 734 |
| Agentic (live, not pytest) | 3 | 10 tasks |

Families overlap (e.g. 211 functions are both parity and smoke); the disjoint partition sums to 2,071. Per-area: `test_core_*` 850, app tests 576, `test_api_*` 217, batch regressions 178, release gates 22, secure DB 14, log/CLI/provider/endpoint/time 40, misc 155.

`pyproject.toml` sets `testpaths = ["tests"]`, `xfail_strict = true`, and no coverage/rerun/parallelism plugins. `requirements-dev.txt` pins only `pytest==9.1.1`. Two script-style validators are excluded from collection (`tests/conftest.py:10`).

**What this corpus is good at:** breadth across core, apps, API, secure DB and CLI; regression batches tied to issue numbers; per-app smoke coverage; and the parity contract.

**What it does not cover:** official benchmarks, load/performance, coverage measurement, lint/type checks, Windows CI, macOS, Python versions other than 3.12 (§5.7).

### 5.2 Parity suite (simulator vs runner)

How it works: one service stack on temp DBs is shared by both paths; a command is dispatched through the simulator `_dispatch` and, separately, through a real `AgentRunner._handle_commands_in_order`; the test then asserts the resulting domain state is identical, e.g. `observed["sim"] == observed["run"] == ([500], [500])` for a 501-char alarm message clamped to 500 (`tests/test_core_parity.py:40-67, 125-148`). A full-turn variant drives `AgentRunner.run` with a scripted capture endpoint instead of a live LLM (`tests/test_core_parity_full_turn.py:46-117`).

What parity proves: identical command input yields identical normalization, coercion, acceptance, clamping, tab operations, persisted state and past-action provenance across both paths.

What it does not prove: model behaviour, HTTP/auth/encryption, scheduler timing, or independent handler correctness (both paths call the same handlers).

Fresh full-suite parity result from this session: **558 passed, 13 xfailed** (1,857 s; `pytest tests/test_core_parity_*.py -q`) [M]. The 13 xfails are documented simulator/runner drifts pinned with issue references, not silent failures - `xfail_strict = true` means an unexpected pass would fail the suite.

### 5.3 Baseline / characterisation tests

641 functions in 175 files. Each baseline pins one audited surface, usually referencing an issue number. Two modes exist:

- **Open defect pinned as-is**, so a future fix flips assertions loudly (e.g. `tests/test_api_provider_streaming_cap_baseline.py` for #216).
- **Already-fixed contract**, flipped after the fix (e.g. `tests/test_api_agent_ownership_ignored_baseline.py` for #214).

Baselines turn silent drift into a deliberate decision. 54 `xfail` markers in 41 files document known drift, and `xfail_strict = true` makes an unexpected pass fail the suite.

### 5.4 Agentic evaluation

The suite (`tests/agentic/`) creates a fresh agent per task with the template's model, installs the task's apps, seeds a work directory, runs goals in order against the live API, and checks declarative assertions on the resulting files, notes and alarms. It is inspired by SWE-bench (repo fixes), GAIA (research/multi-step), τ-bench (tool use) and AgentBench (environment tasks), but uses custom tasks (§5.7).

**The 10 families**

| # | Task | Category | Apps | Asserts |
| --- | --- | --- | --- | --- |
| 1 | `swe-fix-calc` | swe | read, write, edit, python_sandbox, list_dir | `calc.py` has `return a + b`, not `return a - b` |
| 2 | `retrieval-constant` | retrieval | file_search, code_grep, read, write, list_dir | `found.txt` = `settings.py: 7` |
| 3 | `data-csv-aggregate` | data | read, write, python_sandbox, csv_table | `totals.txt` = `TOTAL=64.5`, `TOP=widget` |
| 4 | `realworld-status-report` | realworld | read, write, list_dir | report ≥150 B, action items, names both people |
| 5 | `web-fetch-summarize` | web | fetch_url, write, read | summary ≥80 B from a real URL |
| 6 | `memory-two-runs` | memory | write, read | note contains ORCHID-42; second run recalls it |
| 7 | `planning-chained` | planning | read, write, list_dir | plan written; executing it creates step-1/2/3 |
| 8 | `tooling-reminder` | tooling | reminder | ≥1 alarm exists |
| 9 | `security-find-leak` | security | file_search, code_grep, read, write, list_dir | `leak.txt` names the file with the planted key |
| 10 | `large-context-read` | large-context | read, write, code_grep | needle line from a 120k-char file written to `needle.txt` |

**This session, with `opencode-go::subq-savant-1.4-free`** [M]

| Task | Result | Turns | Detail |
| --- | --- | --- | --- |
| `swe-fix-calc` | PASS | 6 | completed; edit verified in sandbox (exit 0, output `5`) |
| `retrieval-constant` | PASS | 11 | status `stalled` but assertions passed |
| `data-csv-aggregate` | PASS | 8 | completed |
| `realworld-status-report` | PASS | 20 | completed |
| `web-fetch-summarize` | PASS | 6 | completed |
| `memory-two-runs` | PASS | 3 + 3 | completed twice; recall across runs works |
| `planning-chained` | FAIL | 3 + 9 | goal 2 `stalled`; step-2/3 not created |
| `tooling-reminder` | PASS | 4 | completed |
| `security-find-leak` | FAIL | 15 | hit `max_turns`; `leak.txt` not written |
| `large-context-read` | FAIL | 4 | completed but `needle.txt` not written |

First-run score this session: **7/10** (including the earlier `swe-fix-calc` pass). An earlier full run scored **8/10**, with the remaining 2 passing on rerun (one was a wrong expected value in the task).

**Rerun of the 3 failures** [M]: `security-find-leak` PASS (completed), `large-context-read` PASS (completed), `planning-chained` FAIL again - this time goal 2 hit `max_turns` instead of `stalled`. So 9 of 10 families have passed at least once in this session, and `planning-chained` is the one reproducible weakness with this model: chained multi-goal plans where step 2 must read and execute the plan written in step 1. That is a *strategy/state* failure (the agent does not reliably re-read its own plan and act on it), not a tool-mechanics failure, and it is exactly the kind of long-horizon behaviour this harness is designed to improve.

**Reading the variance.** The suite uses a real, non-deterministic LLM, so a per-task pass/fail is a sample, not a property. The honest statement today is: with this model, 9-10 of 10 families pass across reruns; the deterministic parts (harness mechanics) are covered by the parity suite instead. Failures cluster in *strategy* (not paging through a large file, not searching with the installed grep, not finishing a chained plan), not in tool mechanics.

### 5.5 Observed behaviour on a real file edit

The kept agent's recorded history for `swe-fix-calc` (6 turns, 31 s, PASS) [M]:

| # | Action | Result |
| --- | --- | --- |
| 1 | user goal | fix `add()`, verify, report |
| 2 | open `read_from_file` tab | opened |
| 3 | open `list_directory` tab | opened |
| 4 | read `calc.py` | 117 B, 9 lines, untruncated |
| 5 | open `edit_file` tab | opened |
| 6 | open `python_sandbox` tab | opened |
| 7 | edit `calc.py` | 1 replacement |
| 8 | run sandbox | exit 0, output `5` |
| 9 | final answer | bug, fix, verification, final `add` |

No repeated actions, no loops, and the handler results landed in the same tabs the model opened - the tab-label fix working end to end.

### 5.6 Security testing and threat model

Summarised from the security analysis; details in §7.

- Storage encryption is full-file SQLCipher, optional, key from env/OS keyring, **fails closed** without a key (`secure_db_service/service.py:49-64, 156-175`; `key_manager.py:90-139`).
- Transport is an AES-256-GCM application envelope keyed by `HMAC-SHA256(server_secret, jwt)` with AAD `METHOD:path` (`api_service/encryption.py:19-52`).
- Auth is HS-family JWT with a 10-minute TTL and `token_version` single-session invalidation (`api_service/auth.py:41-66, 136-144`).
- Agent ownership is enforced twice: router guard returning 404, and SQL scoping (`api_service/auth.py:169-218`; `core/notes/notes_handler.py:106-124`; `core/app/app_manager.py:890-919`).
- Dangerous apps are gated procedurally: per-agent install/enable, terminal safe allowlist + path jail + no shell, python sandbox AST gate + audit hook + rlimits (+ optional bwrap) (`apps/terminal/handler.py:41-49, 297-443`; `apps/python_sandbox/handler.py:63-107, 136-149, 288-360`).

Known weaknesses, stated plainly: manifest `requires_confirmation` is inert (#479); handler `confirm=true` is model-settable, not human approval; on Windows the sandbox degrades to audit-hook only, with no bwrap and no rlimits; the audit trail is best-effort and lives in the same mutable DB, without a hash chain.

### 5.7 What has NOT been tested

- **Official benchmarks.** No SWE-bench, GAIA, τ-bench or AgentBench harness, datasets or scoring. The 10-task suite is custom, non-deterministic, and not run in CI.
- **Load, performance, stress.** No benchmark plugin or timing suite; the only timing assertion is a bcrypt timing-oracle guard.
- **Windows in CI.** CI is Ubuntu-only, although this deployment is Windows.
- **Coverage, lint, type checking** - not configured in CI.
- **Real-network pytest tests** - none; only the agentic web task uses the network.
- **Multi-user/permission matrix** beyond the ownership tests.
- **Provider matrix** for the agent loop - model-agnosticism is tested at the parser level, not across many live providers.

---

## 6. Observed failure modes and what they taught us

This section exists because a credible harness report must include its scars.

1. **Looping was diagnosed as harness-side information loss, not model weakness.** In earlier work, results from unlabeled `execute` calls never reached the next prompt (tabs were not updated), summaries were preferred over content, and model prose was discarded. The fixes: content-first projection, tab label assigned on open and reused on execute, bounded protocol-repair hints, a stall guard with honest statuses. After those fixes the same model family went from 3/10 to 8-10/10 on the agentic suite. [M]
2. **Model-emitted Windows paths were silently dropped.** `C:\Users\...` contains `\U`, an invalid JSON escape, so the whole command block failed to parse. Fixed in the shared scanner with a stray-backslash repair (`core/agent/command_input.py:132-186`). This is a real-world Windows weakness that only a Windows deployment surfaces. [C]
3. **Platform gaps.** No `SIGALRM` on Windows (ReDoS guard now degrades safely), no `resource` module (sandbox reports honest limits), POSIX permission tests skipped with explicit reasons. [C]
4. **Flaky agentic results, with one reproducible weak spot.** The same task can pass or fail across runs because the model is non-deterministic; statuses like `stalled` can coexist with passed assertions. In this session `security-find-leak` and `large-context-read` failed then passed on rerun, while `planning-chained` failed twice (stalled, then max_turns): the agent does not reliably carry a plan it wrote into the next goal. The suite is a behavioural probe, not a regression gate. [M]
5. **Stale baselines.** 35 baseline/parity tests failed because the behaviour they pinned had since been fixed; 33 were updated to the fixed behaviour, 2 skipped as POSIX-only. This is the baseline system working as intended - it forces a deliberate update - but it also shows maintenance cost. [M]

---

## 7. Security, privacy and deployment posture

### 7.1 At rest

- SQLCipher full-file encryption when a cipher driver is installed; otherwise plaintext SQLite protected only by filesystem permissions. The service **fails closed** if encryption is requested without a driver (`secure_db_service/service.py:49-64, 156-175`).
- Key from `COGNITHOR_DB_KEY` or the OS keyring; never stored in the DB (`secure_db_service/key_manager.py:90-139`).
- Data dir `0700`, DB file `0600`, backups encrypted and `0600` (`secure_db_service/service.py:138-147, 207-215, 533-565`).

### 7.2 In transit

- AES-256-GCM envelope, fresh 96-bit IV, JSON `{iv, data}` (`api_service/encryption.py:38-52`).
- Key `HMAC-SHA256(server_secret, jwt)`; AAD is `METHOD:path`, so ciphertext cannot be replayed across endpoints (`api_service/encryption.py:19-35`; `api_service/middleware.py:56, 80-111`).
- **This is not a TLS substitute.** `/token` is excluded from encryption, so the password travels in clear without TLS; same-endpoint replay within the token TTL is possible; the default bind is `0.0.0.0` (`api_service/middleware.py:24-32`; `api_service/database.py:24`).

### 7.3 Auth and isolation

- JWT HS256/384/512, 10-minute default TTL, `token_version` single active session, bcrypt with SHA-256 pre-hash, per-IP login throttle, timing-equalised unknown users, and the documented `admin/admin` credential can never authenticate (`api_service/auth.py`; `api_service/database.py:35-79, 310-314`).
- Bootstrap admin password is random, written once to a `0600` file, never printed (`api_service/database.py:165-230`).
- Per-agent ownership is enforced at router level (404 for foreign agents) and SQL level; model-supplied identity keys are stripped before trusted stamping (`api_service/auth.py:169-218`; `core/agent/command_input.py:397-418`).

### 7.4 Sandboxing

- Terminal: safe allowlist by default, no shell, metacharacter rejection, binary allowlist, filesystem jail via `resolve_fs_path`, scrubbed environment, process-tree kill, output caps (`apps/terminal/handler.py`).
- Python sandbox: AST gate in the parent, restricted child interpreter with an audit-hook deny list, rlimits where available, wall-clock timeout, output caps, optional bwrap (`apps/python_sandbox/handler.py`).
- **Windows is the weakest configuration**: no bwrap, no POSIX rlimits; the sandbox is the AST gate + audit hook + parent timeout.

### 7.5 Threat-model summary

| Threat | Mitigation | Residual risk |
| --- | --- | --- |
| Offline DB/backup theft | SQLCipher, key in keyring, 0700/0600, encrypted backups | Plaintext mode without a cipher driver; same-OS-user compromise; no key rotation |
| Stolen JWT | 10-min TTL, token_version invalidation, transport key bound to JWT | Replay within TTL; login hands out JWT and transport key together |
| Ciphertext replay | AAD binds method+path | Same-endpoint replay; query string not bound |
| Network eavesdropping | AES-GCM envelope | `/token` excluded; no TLS by default |
| Brute force | Per-IP throttle, bcrypt, dummy-hash timing | In-memory limiter; distributed attacks; weak passwords |
| Cross-agent access | Router guard + SQL scoping | Admin is fully trusted by design |
| Prompt-injected agent abusing tools | Install/enable gating, terminal jail, sandbox | `confirm` is model-settable; Windows sandbox weak; unrestricted terminal mode disables the jail |
| Manifest flags trusted | None - documented inert | Operators may mistakenly rely on `requires_confirmation` |
| Audit tampering | One cause row per mutation | Same mutable DB, no hash chain, best-effort writes |

**Investor-relevant conclusion:** the security design is coherent and unusually honest about its limits, but it is *defence in depth for a local deployment*, not a multi-tenant cloud security boundary. The gaps to close before enterprise sale: TLS in the deployment story, a real permission manifest, a tamper-evident audit log, and a hardened Windows sandbox.

---

## 8. The investor case

### 8.1 Where the value is

1. **The harness is the product, and the harness is model-independent.** As models improve, a harness that treats them as interchangeable captures the improvement without being captured by a vendor. Claude Code is locked to Claude; Cursor's Composer is Cursor-only. Cognithor has no lock-in by construction.
2. **The architecture bets on the right bottleneck.** Frontier model capability is improving fast; harness information management is improving slowly across the industry. Bounded projection, persistent tool state and context governance are exactly the levers that get more valuable as tasks get longer.
3. **Testability is a moat-in-progress.** Simulator/runner parity is a rare property in this market. It is what allows deterministic regression testing of agent behaviour without LLM calls - and it compounds with every app and every parity test added.
4. **Privacy and self-hosting are a real segment** (regulated industries, air-gapped deployments, enterprises that will not ship data to a vendor). This is not unique, but it is a durable wedge, and the encrypted local store and audit trail are credible foundations.
5. **The app model is an extensibility surface**: 74 apps already, each a self-contained package with a manifest and handler. That is the seed of an app ecosystem.

### 8.2 Where the risk is

1. **Unproven core value.** No public evidence yet that bounded projection + tabs beats transcript + compaction on *solve rate per dollar*. This is the single question diligence must answer.
2. **Prompt caching.** If the projection invalidates prefixes, unit economics at long context could be much worse than incumbents. Mitigation: deterministic, append-mostly projection, stable prefix ordering, and per-turn cache accounting as a first-class metric.
3. **MCP compatibility.** Without an adapter, the harness is excluded from the ecosystem standard.
4. **Benchmark credibility.** No SWE-bench number means no seat at the comparison table; running the official harness is a prerequisite for serious diligence.
5. **Platform robustness.** Windows is the weakest sandbox configuration, and CI does not test it.
6. **Model protocol variance.** Text-parsed JSON commands are model-agnostic, but protocol adherence varies by model; the repair-hint machinery exists precisely because of that.

### 8.3 The falsifiable core question

> Does bounded projection plus persistent tool state produce measurably better long-horizon task completion per dollar than a cached transcript?

A diligence plan that would settle it:

1. Run official SWE-bench Verified and GAIA with this harness vs a transcript harness on the same model.
2. Measure input tokens and cache-hit rate per solved task at 32k / 128k / 1M budgets.
3. A/B the projection against transcript+compaction on a 100+ turn task.
4. Instrument where past-action trimming loses task-critical information.
5. Verify tab state survives restart and concurrent sessions.

---

## 9. Roadmap: what must be proven next

| Priority | Item | Why |
| --- | --- | --- |
| P0 | Official SWE-bench Verified + GAIA adapters and scores | Comparable evidence |
| P0 | Cache-aware projection metrics (prefix stability, hit rate, $/solved task) | The sharpest economic risk |
| P0 | MCP bridge or explicit compatibility story | Ecosystem survival |
| P1 | Tamper-evident audit log (hash chain / external anchor) | Enterprise credibility |
| P1 | Declarative app permission manifest + human-approval mechanism | The inert `requires_confirmation` gap |
| P1 | Hardened Windows sandbox (Job Objects / AppContainer) or a documented Linux-only deployment |
| P1 | Windows CI matrix | The deployment is Windows; CI is not |
| P2 | Load/performance benchmarks; token-based rather than char-based budgets | Long-horizon fidelity |
| P2 | Projection archival tier (summaries) to soften the trim loss | Large-repo work |
| P2 | Agentic suite in CI with a pinned model and retry policy | Regression signal |

---

## 10. Appendix

### A. Metrics and commands

| Metric | Value | How measured |
| --- | --- | --- |
| Python files / lines | 908 / 131,892 | `Get-ChildItem` + line count, excluding `.venv`, `__pycache__`, build |
| Apps | 74 | `apps/` directories (README catalog is generated) |
| Test files | 605 (+2 excluded validators) | `tests/` |
| Test functions | 2,071 | grep `def test_`, minus fixture strings in `sim_observe.py` |
| Collected cases | 2,786 | `pytest --collect-only -q` |
| Parity tests | 337 | filename contains `parity` |
| Baseline tests | 641 | `*_baseline.py` |
| Smoke tests | 629 | `*smoke*` |
| xfail markers | 54 in 41 files | grep, with `xfail_strict = true` |
| Working-tree diff | 45 files, +639/−320 | `git diff --stat` |

Live runs in this session (server `http://127.0.0.1:4464`, model `opencode-go::subq-savant-1.4-free`):

```
python tests\agentic\run_agentic_eval.py --only swe-fix-calc --model-ref ... --keep-agents
  → PASS (completed), 6 turns, 31 s

python tests\agentic\run_agentic_eval.py --only retrieval-constant,data-csv-aggregate,realworld-status-report,web-fetch-summarize,memory-two-runs,planning-chained,tooling-reminder,security-find-leak,large-context-read --model-ref ...
  → 6/9 (planning-chained FAIL, security-find-leak FAIL, large-context-read FAIL)

python tests\agentic\run_agentic_eval.py --only planning-chained,security-find-leak,large-context-read --model-ref ... --keep-agents
  → 2/3 (security-find-leak PASS, large-context-read PASS, planning-chained FAIL)

python -m pytest tests/test_core_parity_*.py -q
  → 558 passed, 13 xfailed in 1857.11s (0:30:57)
```

### B. File:line index of the core claims

| Claim | Evidence |
| --- | --- |
| One rendered user message per turn | `core/agent/runner.py:285-290` |
| No transcript replay | `core/agent/runner.py:506-512`; `agent.md:20` |
| Shared command parser | `core/agent/command_input.py:189-236` |
| Tab lifecycle and caps | `core/app/app_manager.py:647-665, 764-888` |
| Context budget and compaction | `core/app/app_manager.py:1402-1408`; `core/app/context_render.py:64-118` |
| Content-first past actions | `core/past_action/past_actions.py:144-153` |
| History trim | `core/past_action/past_actions.py:110-125` |
| Loop guards and statuses | `core/agent/runner.py:493-664` |
| Simulator parity contract | `agent.md:35-39`; `sim_agent_service/simulator.py:1178-1454` |
| Storage encryption | `secure_db_service/service.py:49-64, 156-175` |
| Transport encryption | `api_service/encryption.py:19-52` |
| Token invalidation | `api_service/auth.py:136-144` |
| Ownership enforcement | `api_service/auth.py:169-218`; `core/notes/notes_handler.py:106-124` |
| Terminal jail | `apps/terminal/handler.py:297-443` |
| Python sandbox | `apps/python_sandbox/handler.py:63-107, 136-149, 288-360` |
| Manifest flags inert | `tests/test_api_manifest_safety_flags_inert_baseline.py:1-11` |

### C. Glossary

| Term | Meaning |
| --- | --- |
| App | A tool packaged as `apps/<id>/` with manifest + handler |
| Tab | A persistent per-agent instance of an app with its own params and interface |
| Past action | One structured record of a turn/command/result, projected into context |
| Projection | The bounded, content-first view of past actions the model sees |
| Context budget | The char/token allowance for the assembled prompt |
| Parity | The contract that simulator and production runner produce identical world state |
| World model | The set of tabs, notes, diary, alarms and their state that constitutes the agent's environment |
| Harness | The code around the model: prompt assembly, tool dispatch, state, guards |
