# [P2] Date parser reimplemented in 3 apps with divergent contracts (leverage)

- Status: done
- Area: leverage
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/claim_audit/handler.py:492-505` (`_parse_date(raw)` → `date | None`; bare `YYYY` accepted → Jan 1 via `_YEAR4` at `:459`; invalid → silent `None`), caller `:530` (`item.get("date")`)
  - `apps/source_rank/handler.py:50-57` (`_parse_date(value)` → `date | None`; `fromisoformat(text[:10])` only, **no** bare-year / year-month fallback; invalid → silent `None`), callers `:140` (`row.get("date")`), `:259` (`params.get("reference_date")`)
  - `apps/temporal_audit/handler.py:110-121` (`_parse_date(raw)` → `(date | None, error)` tuple; regex `_DATE_RE` at `:56` accepts `YYYY | YYYY-MM | YYYY-MM-DD` with day/month defaulting to 1; invalid → specific error string), callers `:214-215`, `:266`, `:303`, `:417`
  - `apps/_lib/` has only `fs.py`, `interface.py`, `output.py`, `path_guard.py` — no date helper; `proposals/_lib-requests.md` has no date-parsing request. Distinct from #448 (dotted-path JSON resolver — different primitive, disjoint apps), #281 (`datetime → str` ISO-seconds serializer in agent-time apps, opposite direction), and #037/#165/#197/#422 (core command `wait_until`/`set_alarm` time parsing, not app JSON payloads).

## Problem

Three apps independently reimplement "parse a model-supplied date string", and
the three contracts disagree on return shape, accepted inputs and invalid-input
behavior:

```python
# apps/claim_audit/handler.py:492 -> date | None
def _parse_date(raw):
    if raw in (None, ""): return None
    s = str(raw).strip()
    try: return date.fromisoformat(s[:10])
    except (ValueError, TypeError): pass
    if _YEAR4.match(s):                  # bare YYYY -> Jan 1
        try: return date(int(s), 1, 1)
        except ValueError: return None
    return None                          # invalid -> silent None

# apps/source_rank/handler.py:50 -> date | None
def _parse_date(value) -> Optional[datetime.date]:
    text = str(value or "").strip()
    if not text: return None
    try: return datetime.date.fromisoformat(text[:10])
    except ValueError: return None       # no bare-year / year-month fallback

# apps/temporal_audit/handler.py:110 -> (date | None, error)
def _parse_date(raw):
    if raw in (None, ""): return None, ""
    s = str(raw).strip()
    m = _DATE_RE.match(s)                # YYYY | YYYY-MM | YYYY-MM-DD
    if not m: return None, f"invalid date {s!r} (want YYYY|YYYY-MM|YYYY-MM-DD)"
    try: return date(int(m.group(1)), int(m.group(2) or 1), int(m.group(3) or 1)), ""
    except ValueError: return None, f"invalid date {s!r}"
```

Observable divergence from the same model-supplied value: `"2024"` is accepted
as `2024-01-01` by `claim_audit` and `temporal_audit` but silently rejected by
`source_rank`; `"2024-05"` is accepted only by `temporal_audit`; an invalid
string yields a silent `None` in two apps and a specific error string in the
third. All three consume values taken from posted/recorded app payloads
(`item.get("date")`, `row.get("date")`, `item.get("as_of")`), so the same agent
data produces different results depending on which app reads it.

## Why it matters (vision link)

VISION.md:34 names exactly this gap: "missing shared helpers in `apps/_lib/`
that N apps reimplement." COORDINATION.md:5 forbids apps importing each other,
so each app is forced to copy the primitive; COORDINATION.md:19/24 make `gate`
the sole owner of `apps/_lib/`, which is why this must be filed rather than
fixed by a builder directly. Three divergent copies of one parsing rule also
undermine VISION.md:3-4 ("the agent's whole world is its open tabs") — the world
the agent sees changes with which app happens to parse the field.

## Suggested fix

1. `gate` adds `apps/_lib/dates.py::parse_date(value, *, with_error=False,
   allow_partial=True)`: normalize `strip()`, accept `YYYY | YYYY-MM |
   YYYY-MM-DD` defaulting month/day to 1, return `date | None` or
   `(date | None, error)`; `allow_partial=False` reproduces `source_rank`'s
   strict full-date-only behavior.
2. The three apps import the helper and delete their local `_parse_date` copies
   and `_YEAR4`/`_DATE_RE` regexes, passing flags that preserve each app's
   current return shape byte-for-byte (no change to rendered rows or error
   strings). No `core/` edit; `apps/_lib/` is gate-only per COORDINATION.md:19/24.
3. Observe (don't assert) via `python -m cli_service.server -s` /
   `tests/sim_observe.py`: feed `"2024"`, `"2024-05"`, `"2024-05-06"` and
   `"bad"` to each app and read the rebuilt tab to confirm accepted/rejected
   rows and error text still match current behavior.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

