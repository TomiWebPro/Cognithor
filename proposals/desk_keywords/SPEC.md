# Proposal: `desk_keywords` (mem)

Status: proposed (PR #1) — not yet accepted by gate. See `proposals/README.md`.

## Purpose (the weakness)

Every turn `get_agent_context` rebuilds the desk from open-tab text. When that
text exceeds the char budget (`_DEFAULT_CONTEXT_CHAR_BUDGET = 32_000`, or
`context_window * 4` when the window size is known), `_compact_tab_section` in
`core/app/app_manager.py` keeps the tab header and replaces the body with
`[compacted: N chars hidden]`. If headers alone still overflow, whole tabs
disappear behind `[+N tabs hidden by context budget — reopen to view]`. Stored
`interface_text` is never rewritten; only the assembled prompt is compacted.

What is lost is not a summary, it is the exact words. `memory_search` recalls a
note only when every whitespace-separated term in the query is a substring of
the note (`apps/memory_search/handler.py`, `all(t in low for t in terms)`). A
paraphrase ("the encryption setting") does not find `sqlcipher`. Once the body
is hidden the model cannot form that query either, because the terms are no
longer on the desk.

Saving prose notes makes this worse. A note title is capped at 120 chars
(`_NOTE_TITLE_MAX_CHARS`), at most 25 note tabs render per turn
(`_MAX_NOTE_TABS_PER_CONTEXT`), notes default to a 10-interaction lifetime, and
note bodies are themselves eligible for compaction. A long retelling costs
budget and still misses later AND searches.

`desk_keywords` is a read-only app that reads the stored tab text, extracts a
few exact terms per tab, and puts them back on the desk in a form small enough
to survive the next compaction. It does not summarize, and it does not modify
tabs or notes.

## What to extract

Read the stored tab text, not the prompt the model sees:
`list_open_tabs(..., include_interface=True)` still returns the full render
after the prompt has been compacted (`AppHandlerContext.list_open_tabs`).
Ephemeral tabs are rendered on read (issue #323), so the words survive in
storage. The app's job is to pull a few of them out.

A term is worth keeping when all of these hold:

1. **Not a stopword and not interface boilerplate.** Reuse the shape of
   `relevance_score`'s fixed stopword set (`apps/relevance_score/handler.py`)
   and add a second set for Cognithor chrome: `success`, `truncated`, `error`,
   `chars`, `params`, `result`, `query`, `matches`, `interface`, `budget`,
   `compacted`, `hidden`, `tab`, plus app ids and tier names.
2. **Distinctive.** Score by inverse tab frequency (IDF over the scanned tabs):
   a term in many tabs is either the task or chrome; a term in one tab is a
   candidate identifier. Keep one-off identifiers (path, symbol, id, number)
   even at frequency 1 — that is what an AND search needs and what plain
   frequency ranking drops.
3. **Stable.** The exact string must appear in the note and in a later query. No
   stemming, no paraphrase, no case changes beyond `lower()`. Emit one
   whitespace-free token per key: `memory_search` splits and dedupes the query
   on whitespace, so a multi-word key silently becomes two AND terms.
4. **Safe.** Never emit a credential-shaped term (see Redaction).

Caps and defaults: read at most 4_000 chars per tab and 50 tabs; keep at most 6
keys per tab and 12 desk keys; reuse 4–6 terms in the query. Priority when
trimming: path-like (contains `/`, `.py`, `:`), code-like (contains `_` or mixed
case), ids and numbers, then shared words by IDF, then length.

## Redaction (required)

Tab bodies are tool output and may contain credentials. A key that leaks a
secret into a durable note is worse than a missed match. Drop a candidate when:

- it matches a secret shape: `sk-...`, `ghp_...`, `github_pat_...`,
  `AKIA[0-9A-Z]{16}`, `xox[baprs]-...`, a JWT (`eyJ...`), a PEM block marker, or
  a 32+ char hex/base64 run;
- it comes from a line containing `password`, `secret`, `token`, `api_key`,
  `authorization`, or `bearer`, regardless of shape;
- it is a `key=value` whose key matches those names, or a URL with userinfo.

The note body carries keys and tab metadata only — never a slice of tab text.
`redact` defaults to true and cannot be disabled by the model.

## How reuse saves

One extraction, three uses. The app tab stays small, so it is what remains when
fat tabs compact.

- **On the desk.** The rendered card is a few lines: per-tab keys, the
  desk-level set, the exact `memory_query` string (also term-per-line), and the
  note title. The model copies, it does not retype.
- **As the save.** The note title is the joined keys; the body is one line per
  tab: keys, app id, tab id, and a path if the tab had one. The full text stays
  in the stored tab or the file. The note is a key, not a copy.
  `note_sketch.max_interactions` defaults to 50 (a note that expires after 10
  interactions is gone before the search that needs it). The card also warns
  that at 25 note tabs the note may not render while `memory_search` can still
  find it in storage.
- **As the lookup.** The same string is the `memory_search` query, and the same
  terms feed `code_grep`, `file_search`, or `web_search` without re-reading the
  hidden body.

`context_audit` already estimates reclaimable chars and proposes a close list;
it does not know which words must be copied out first. This app is that step:
run `desk_keywords`, save the sketch, then close the fat tabs.

## Shape

Extension-only: `apps/desk_keywords/manifest.py` + `handler.py`. Stdlib,
read-only, no network. Read tabs through `list_open_tabs` with a char cap per
tab and a tab cap. Emit:

- `success`, `tabs_scanned`, `tabs_skipped`, `truncated`
- `rows`: `[{tab_id, app_id, label, keys, chars_read, truncated}]`
- `desk_keys`: ordered list (max 12)
- `memory_query`: the 4–6 term string (also emitted term-per-line)
- `note_sketch`: `{title, content, max_interactions}` ready to paste into
  `create_note`

Manifest sketch:

```python
MANIFEST = {
    "app_id": "desk_keywords",
    "name": "Desk Keywords",
    "description": (
        "Read-only: extract exact keywords from stored tab text so a compacted "
        "body stays searchable. Emits per-tab keys, a desk key set, an AND-safe "
        "memory_search query and a note sketch. Stdlib, no network."
    ),
    "version": "0.1.0",
    "author": "ideate",
    "icon": "🔑",
    "parameters": [
        {"name": "op", "type": "string", "required": False, "default": "scan",
         "enum": ["scan", "clear"], "description": "scan tabs (default) or clear tab state."},
        {"name": "max_tabs", "type": "integer", "required": False, "default": 50},
        {"name": "max_chars_per_tab", "type": "integer", "required": False, "default": 4000},
        {"name": "max_keys_per_tab", "type": "integer", "required": False, "default": 6},
        {"name": "max_query_terms", "type": "integer", "required": False, "default": 6},
        {"name": "include_apps", "type": "string", "required": False, "default": "",
         "description": "Optional comma-separated app_id filter."},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "rows", "type": "list", "required": False},
        {"name": "desk_keys", "type": "list", "required": False},
        {"name": "memory_query", "type": "string", "required": False},
        {"name": "note_sketch", "type": "dict", "required": False},
        {"name": "truncated", "type": "boolean", "required": False},
    ],
    "timeout_seconds": 10,
}
```

Do not write the note inside the app. Saving stays the model's action so a
human can see the keys in the simulator before anything is stored.

## Test plan / acceptance

- Unit: fake tab list containing a path, a symbol, a repeated chrome word, a
  number and a fake `sk-` secret. Assert the path/symbol survive, chrome is
  dropped, and the secret appears in no output field.
- Unit: more than `max_query_terms` candidates → the query stays at the cap and
  every term is whitespace-free.
- Unit: title over 120 chars → lowest-priority keys are dropped whole; no
  partial token is emitted.
- Sim (`tests/sim_observe.py` style): open a fat tab, let the budget compact
  it, run `desk_keywords`, `create_note` from the sketch, then `memory_search`
  with `memory_query` returns that note.

## What this does not do

- It does not change `_compact_tab_section`. Putting keys inside the marker is a
  core change; the stored text is already readable from an app.
- It does not write the note, close tabs, or summarize bodies.
- It is not a memory the agent did not write: if the model never runs the app
  and never saves the note, recall still fails.
