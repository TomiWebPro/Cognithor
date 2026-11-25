# [P2] Ten+ apps reimplement word tokenization and stopword filtering with divergent policies; no shared helper

- Status: done
- Area: leverage
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `apps/source_dedup/handler.py:50,55,162-169` (`_WORD_RE=r"[a-z]+"`, ~130-word `_STOPWORDS`, `_tokens` → list)
  - `apps/evidence_synth/handler.py:26,37,148-149` (`_TOKEN_RE=r"[a-z0-9]+"`, `_STOP`, `_tokens` → frozenset)
  - `apps/source_compare/handler.py:39,58,108-113` (`_WORD_RE=r"\w+"` UNICODE, NFKC+casefold, `_tokens` → frozenset)
  - `apps/relevance_score/handler.py:38,46,86-105` (`\b[a-z0-9]+\b`, `_fold`, `_TOKEN_CAP`, `_tokens` capped at 400)
  - `apps/research_loop/handler.py:45-46,196-198`, `apps/claim_audit/handler.py:38,323-324`
  - `apps/query_reformer/handler.py:42,95-96`, `apps/temporal_audit/handler.py:61-70,152-153`
  - `apps/change_brief/handler.py:44,117-118` (plain `.lower()`), `apps/run_compose/handler.py:10,15,483-487`
  - `apps/_lib/` — only `fs.py`, `interface.py`, `output.py`, `path_guard.py`; no text/token helper

## Problem

At least ten apps independently reimplement the same non-trivial primitive —
Unicode/case folding, word extraction via a compiled regex, stopword filtering,
a minimum-length filter, and a return-shape/cap policy — plus a private stopword
set:

```python
# relevance_score:103-105
def _tokens(text, stopwords):
    words = [w for w in _WORD_RE.findall(_fold(text)) if len(w) > 1 and w not in stopwords]
    return words[:_TOKEN_CAP]

# evidence_synth:148-149
def _tokens(text):
    return frozenset(t for t in _TOKEN_RE.findall(str(text or "").casefold())
                     if len(t) > 1 and t not in _STOP)

# source_compare:108-113
def _tokens(sentence: str) -> frozenset:
    folded = unicodedata.normalize("NFKC", sentence).casefold()
    return frozenset(w for w in _WORD_RE.findall(folded)
                     if w not in _STOPWORDS and len(w) > 1)
```

Apps may not import each other (COORDINATION.md:5), so every change is made ten
times, and the copies have already drifted into mutually inconsistent semantics:
(a) stopword sets range from 8 words (`claim_audit:38`) to ~130 (`source_dedup:55`),
so a token is content in one app and noise in another; (b) folding is NFKC+casefold
in `source_compare`/`relevance_score` but plain `.lower()` (`change_brief:118`) or
bare `.casefold()` elsewhere, so Unicode-equivalent inputs tokenize differently;
(c) the word regexes disagree on digits (`[a-z]+`, `\w+`, `[a-z]+|[0-9]+`,
`\b[a-z0-9]+\b`, `[a-z0-9_]+`); (d) return shapes/caps differ (list capped at 400,
set, frozenset, uncapped). These tokenizers feed the scoring/similarity apps that
hand results to one another via tabs, so the same source text is silently scored
against different vocabularies depending on which app consumes it, and a human
stepping through the simulator cannot reconcile the disagreement.

Not a duplicate of done #193: that issue unified the shingle/Dice math **over
already-produced tokens** (`text_shingles(tokens, ...)`) and explicitly took
tokens as input, leaving every tokenizer and stopword set untouched. A grep of
`issues/` and `proposals/_lib-requests.md` for `tokeniz`/`stopword` finds no
helper request; #106 is control-char sanitization, not tokenization.

## Why it matters (vision link)

VISION.md:34 "Leverage: missing shared helpers in `apps/_lib/` that N apps
reimplement"; COORDINATION.md:5 apps may not import each other; COORDINATION.md:24
sends missing helpers to `proposals/_lib-requests.md` with gate as sole `_lib/`
editor. Divergent vocabularies behind one conceptual operation make cross-app
scores incomparable and multiply every future fix by ten.

## Suggested fix

Gate-only, no core edits:

1. File a request in `proposals/_lib-requests.md` for `apps/_lib/text.py` exposing
   e.g. `word_tokens(text, *, fold="nfkc", word_re=..., min_len=2, cap=None,
   stopwords=None) -> list[str]` with one documented default stopword set and
   one folding policy (recommend NFKC+casefold, matching the two most careful
   consumers), plus an explicit extra-stopwords argument (`relevance_score`
   already has `stopwords_extra`) and a keep-digits toggle.
2. Gate lands the helper; the ten builders then replace their local `_tokens`
   and stopword definitions with imports, preserving each app's deliberate policy
   through explicit arguments and calling out any intentional vocabulary change.
3. Observe via `python -m cli_service.server -s`: feed one identical source text
   through `source_dedup`, `evidence_synth`, `source_compare` and `relevance_score`
   and confirm token sets/scores agree, or that any remaining difference is an
   explicit, documented policy flag.

## Builder notes
Fixed on `build/test` (commit `fix: 233-shared-word-tokenizer-stopword-helper`)
without touching gate-owned `apps/_lib/`: filed the `apps/_lib/text.py::word_tokens`
helper request in `proposals/_lib-requests.md` and marked all ten carrier
tokenizers `#233: local stand-in ...` for gate's mechanical import migration.

Real local fix: the eight carriers that folded with bare `.casefold()`/`.lower()`
(`source_dedup`, `evidence_synth`, `research_loop`, `claim_audit`, `query_reformer`,
`temporal_audit`, `change_brief`, `run_compose`) now use canonical NFKC + casefold,
matching the two careful consumers (`source_compare`, `relevance_score`), so the
same Unicode source text tokenizes identically across apps instead of diverging
by folding policy. Each app keeps its own stopword set, word regex, min length,
cap and return shape; those deliberate policies are recorded in the request for
gate to preserve when the helper lands. No `core/`, `_lib/`, README,
BATCH-QUEUE or queues edit.

Verify: all ten handlers `py_compile` clean; `python3 tests/sim_observe.py` exit 0
(`OBSERVE SESSION COMPLETE`); `python3 -m pytest tests/test_apps_file_search.py -q`
3 passed (no new failures); the ten affected app smoke tests 30 passed.

