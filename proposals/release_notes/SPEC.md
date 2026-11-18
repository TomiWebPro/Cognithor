# Proposal: `release_notes` (dev)

Status: accepted by gate (2026-11-19) — queued in `queues/dev.md`; not built yet. Queue rank: fourth among the unbuilt dev entries (behind `hypothesis_ranker`, `bisect_hint` and `finding_triage`). See `proposals/README.md`.

## Purpose (the weakness)

The coding loop ends at `commit_message` → `git commit`. Everything before it
is gated from six angles, but the step *after* a batch of commits — telling a
human what actually shipped — has no app:

1. **A release is re-summarized by eye every turn.** `git log` gives raw commit
   lines; the agent re-reads them and re-groups them into Added / Changed /
   Fixed / Removed / Security on every context rebuild (VISION.md lens #3),
   so the same release is described differently on different turns and small
   models silently drop commits.
2. **Breaking changes disappear.** A commit message carrying `BREAKING` or a
   `!` marker reads like any other line to the agent; nothing lifts it into an
   explicit breaking-change section, so downstream consumers are not warned.
3. **Untested changes ship unnoticed.** `test_report` judges one run and
   `change_scorecard` gates one change, but there is no release-level join that
   says "these commits have no passing test row".
4. **The two existing "summary" apps are the wrong granularity.**
   `commit_message` writes *one* commit message; `change_brief` assembles a
   review packet for *one* change; `change_scorecard` aggregates gate flags for
   *one* change. None aggregates across a release's commit series, and a human
   stepping into the simulator sees no release artifact.

`release_notes` is a deterministic, offline, tab-state **release-packet
assembler** for the coding loop. From a capped git-log-shaped commit list
(`{hash,date?,message,author?,files?,tests?,breaking?}` — `git log` shape) plus
optional `change_brief` / `change_scorecard` / `test_report` rows, it normalizes
each commit's first line, classifies it into a fixed five-bucket taxonomy with
a `breaking` flag, dedupes, groups by bucket (or date/author), and emits a
capped, human-readable release note with a version/date header, per-bucket
counts, a `breaking` list, an `untested` list (commits with no test pass row
when `require_tests`), a `clean` flag, and ready-to-paste `commit_message` /
`notify` / `answer_draft` / `web_search` / `change_brief` / `task_board`
handoffs. Stdlib `json`/`re`/`collections`, tab-state, no git/filesystem/
network/shell I/O — commits are data only. No new shared helper.

Distinct from `commit_message` (one commit), `change_brief` (one review packet),
`git` (raw log/diff/commit ops, no grouping), `change_scorecard` (one change's
gate flags), `test_report` (one run), `run_report` (compose-run retrospective,
not a commit series), and `bisect_hint` (ranks commits by blame for a failure,
not a release summary). No new shared helper.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "release_notes",
    "name": "Release Notes",
    "description": (
        "Deterministic offline release-packet assembler for the coding loop: "
        "group a capped git-log-shaped commit list into Added/Changed/Fixed/"
        "Removed/Security with breaking + untested flags, emit a human-readable "
        "note and ready-to-paste commit_message / notify / answer_draft / "
        "web_search / change_brief / task_board handoffs. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📋",
    "parameters": [
        {"name": "op", "type": "string", "description": "build|list|clear (default build). build renders the release note.", "required": False, "default": "build", "enum": ["build", "list", "clear"]},
        {"name": "commits_json", "type": "string", "description": "JSON list of {hash,date?,message,author?,files?,tests?,breaking?} commit rows (git log shape); JSON string accepted.", "required": False, "default": "[]"},
        {"name": "version", "type": "string", "description": "Release label for the header (e.g. 1.4.0).", "required": False, "default": "unreleased"},
        {"name": "release_date", "type": "string", "description": "Optional ISO release date for the header.", "required": False, "default": ""},
        {"name": "group_by", "type": "string", "description": "bucket|date|author (default bucket).", "required": False, "default": "bucket", "enum": ["bucket", "date", "author"]},
        {"name": "require_tests", "type": "boolean", "description": "When true, a commit with no test pass row is listed under untested (default true).", "required": False, "default": True},
        {"name": "max_commits", "type": "integer", "description": "Max commits consumed, 1-60 (default 30).", "required": False, "default": 30},
        {"name": "max_entries", "type": "integer", "description": "Max note entry lines emitted, 1-40 (default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per message/reason/hint char cap, 1-500 (default 200).", "required": False, "default": 200},
        {"name": "agent_id", "type": "string", "description": "State owner (trusted harness id injected by the runner).", "required": False, "default": ""},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the last note; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (breaking/untested commits are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "version", "type": "string", "description": "Release label used in the note.", "required": False},
        {"name": "commit_count", "type": "integer", "description": "Commits consumed after dedupe/caps.", "required": False},
        {"name": "entry_count", "type": "integer", "description": "Entry lines emitted.", "required": False},
        {"name": "bucket_counts", "type": "object", "description": "Counts by fixed bucket {added,changed,fixed,removed,security} (zeros included).", "required": False},
        {"name": "breaking", "type": "list", "description": "Capped [{hash,message}] rows with a breaking cue or breaking=true.", "required": False},
        {"name": "untested", "type": "list", "description": "Capped [{hash,message}] rows with no test pass row when require_tests.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no breaking and (if require_tests) no untested commits.", "required": False},
        {"name": "note", "type": "string", "description": "Capped tab-readable release note with version/date header and grouped sections.", "required": False},
        {"name": "commit_hint", "type": "string", "description": "Ready-to-paste commit_message params for a release summary commit.", "required": False},
        {"name": "notify_hint", "type": "string", "description": "Ready-to-paste notify params announcing the release.", "required": False},
        {"name": "answer_hint", "type": "string", "description": "Ready-to-paste answer_draft params with the note as body.", "required": False},
        {"name": "verify_hint", "type": "string", "description": "Ready-to-paste web_search params to check migration notes for breaking changes.", "required": False},
        {"name": "brief_hint", "type": "string", "description": "Ready-to-paste change_brief params for untested commits.", "required": False},
        {"name": "task_hint", "type": "string", "description": "Ready-to-paste task_board.add params for untested/breaking follow-ups.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when commits/entries/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed commits_json, bad caps/group_by or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that built the note (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped last note; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "group_by", "type": "string", "label": "Group By", "description": "bucket|date|author grouping for the note.", "required": False, "default": "bucket"},
        {"name": "require_tests", "type": "boolean", "label": "Require Tests", "description": "Flag commits with no test pass row as untested.", "required": False, "default": True},
        {"name": "max_commits", "type": "integer", "label": "Max Commits", "description": "Maximum commits consumed (1-60).", "required": False, "default": 30},
        {"name": "max_entries", "type": "integer", "label": "Max Entries", "description": "Maximum note entry lines (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per message/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `ReleaseNotesHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  git/filesystem/network/shell I/O — commits are data only and no git command
  is run.
- **State:** the last note lives in this app's own tab via `_update_tabs`
  (tab-authoritative — no module global, no #115 instance, same pattern as
  `bisect_hint`/`change_brief`); `state_json` is an explicit seed/transplant for
  self-tab read-back. `list` re-reads via the injected context, `clear` resets.
  Harness keys trusted; caps/flags via `ctx.get_app_config`
  (`_app_config_from`) with in-action fallback.
- **Decode:** `commits_json` accepts a JSON string or decoded list; a wrapped
  `git.log` / `change_brief` / `test_report` result is also scraped for
  `hash`/`message`/`tests`/`passed`. Control chars scrubbed; first message line
  capped; a commit with no `message` is skipped to an `unresolved` note, never
  invented. Dedupe on normalized first line (keep first hash idempotently).
- **Classification (fixed, documented, case-insensitive word-boundary cue
  tables on the first message line, one bucket per commit, precedence in this
  order):** `security` (`security|secure|vuln|cve|auth|permission|harden`),
  `fixed` (`fix|bug|patch|correct|repair|regression`), `removed`
  (`remove|drop|delete|deprecate|retire`), `added` (`add|feat|feature|
  introduce|new|support`), `changed` (`change|update|refactor|rename|improve|
  bump|upgrade|tune`), fallback `changed` with a `reason=nocue` note. A
  `breaking=true` field or a `BREAKING` / `!` / `breaking change` cue sets
  `breaking=true` regardless of bucket.
- **Join:** `untested` = a commit with no `tests` or `passed=true` test row when
  `require_tests` (absence is never a pass — same rule as `value_provenance`),
  cross-referenced from a supplied `test_report` / `change_scorecard` row by
  short hash or symbol. `bucket_counts` always includes all five keys (zeros
  included). `clean = (not breaking and not untested)` — with `require_tests`
  off, `clean` ignores untested. `group_by` selects the section order; entries
  capped by `max_entries`, rows by `max_commits`.
- **Note:** `version (release_date)` header, one `## Bucket` section per
  non-empty bucket with capped `- <short hash> <message>` lines, a `Breaking:`
  and `Untested:` line. Rendered through `interface.build_interface` +
  `output.truncate_lines` (~50 lines); capped `note` string also returned as a
  plain field.
- **Handoffs:** `commit_hint` = one release-summary commit message;
  `notify_hint` = outbox announcement; `answer_hint` = `answer_draft` body;
  `verify_hint` = `web_search` migration-note query for each breaking change;
  `brief_hint` = `change_brief` review packet for untested commits;
  `task_hint` = `task_board.add` follow-ups. All ready-to-paste params — never
  an executed git command, notification or fabricated test result.
- **get_action_summary:**
  `release_notes: <op> -> commits=<n> breaking=<b> untested=<u> clean=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, stdlib,
  no network/file/shell/git I/O, no execution, no secrets; bounded commits/
  entries/rows/chars; never mutates or runs another app, never asserts a commit
  is correct or a test passed without a supplied row. No new shared helper
  (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `release_notes`, `git`,
   `commit_message`, `change_brief`, `change_scorecard`, `test_report`,
   `notify`, `answer_draft`, `web_search`, `task_board`.
2. `{"open_app":"release_notes","params":{}}` → READ header + "provide
   commits_json" hint.
3. `build` `{"version":"1.4.0","commits_json":[ ... ]}` with six first-line
   messages spanning all five buckets plus one `BREAKING: drop v1 API` → READ
   `commit_count=6`, all five `bucket_counts` keys, `breaking` naming the v1 API
   commit, `clean=false`, and a note with `## Security` / `## Added` / `## Fixed`
   / `## Breaking` sections.
4. Paste `commit_hint` into `commit_message` → READ accepted; `notify_hint` into
   `notify` → READ queued; `answer_hint` into `answer_draft` → READ accepted.
5. Paste `verify_hint` into `web_search` → READ accepted migration-note query;
   paste `task_hint` into `task_board.add` → READ accepted follow-ups.
6. Mark one commit with no test row while `require_tests=true` → READ it in
   `untested` and a non-empty `brief_hint`; paste into `change_brief` → READ
   accepted. Re-run with `require_tests=false` → READ the untested list empty.
7. Add `tests:{"passed":true}` to that commit → re-`build` → READ it gone from
   `untested`; with every commit tested and no breaking → READ `clean=true`.
8. `group_by=date` and `group_by=author` → READ the same commits regrouped
   (same `commit_count`, different section order). Duplicate first lines →
   READ a single deduped entry.
9. Edge/error: malformed `commits_json`, bad `max_commits`/`max_entries`/
   `max_chars`/`group_by`, unknown op → each READ a clean `success=False`; long
   messages + `max_commits=2`/`max_entries=1`/`max_chars=6` → READ
   `truncated=true`.
10. `build`, `list` → READ the note re-read from the tab; close all tabs,
    `build` with a `state_json` seed → READ the same `bucket_counts` (offline
    parity); `clear` → READ empty; `{"list_tabs":true}` → confirm a single
    release_notes tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **dev**

Rationale: it is the missing *post-commit release artifact* of the coding loop,
beside `commit_message` — offline, deterministic, tab-state, stdlib, no git or
filesystem I/O, no execution, no new shared helper, emits params only. Queue
rank: **fourth among the unbuilt dev entries**, behind the three already-pending
`hypothesis_ranker`, `bisect_hint` and `finding_triage` (all three diagnose or
schedule work before the commit; this one reports what shipped after it), so it
does not displace them. It does not overlap `commit_message` (one commit),
`change_brief` (one review packet), `git` (raw log), `change_scorecard` (one
change's gates), `test_report` (one run), `run_report` (compose run retrospective)
or `bisect_hint` (commit blame ranking). Proposed by ideate 2026-11-19.
