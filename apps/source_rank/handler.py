from __future__ import annotations

import datetime
import urllib.parse
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "source_rank"
_DEFAULT_MAX_SOURCES = 12
_MAX_MAX_SOURCES = 30
_DEFAULT_MAX_URL_CHARS = 300
_MAX_MAX_URL_CHARS = 1000
_DEFAULT_FRESHNESS_DAYS = 365
_MAX_FRESHNESS_DAYS = 3650
_DEFAULT_REFERENCE_DATE = "2026-01-01"
_INPUT_CAP = 60          # 2x the max ranked cap — bounded offline input
_DATE_CHARS = 20
_RANK_LINES = 25
_INTERFACE_LINES = 50

# Tracking query params dropped before URL normalization/dedupe.
_TRACKING_PARAMS = {
    "ref", "ref_src", "fbclid", "gclid", "gbraid", "wbraid", "mc_cid",
    "mc_eid", "igshid", "mkt_tok", "vero_id", "oly_enc_id", "spm", "scm",
}
# Common two-label public suffixes where the registrable unit is 3 labels.
_MULTI_SUFFIXES = {"co.uk", "org.uk", "ac.uk", "com.au", "co.jp", "com.br", "co.nz"}


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _cap(value, limit: int) -> str:
    """Whitespace-collapse then cap via the shared output helper (no I/O)."""
    if value is None:
        return ""
    text = " ".join(str(value).split())
    out, _truncated, _total = truncate_text(text, max_chars=limit, marker="")
    return out


def _parse_date(value) -> Optional[datetime.date]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.date.fromisoformat(text[:10])
    except ValueError:
        return None


def _parse_trusted(value) -> list[str]:
    out: list[str] = []
    for part in str(value or "").split(","):
        domain = part.strip().lower().rstrip(".")
        if domain and domain not in out:
            out.append(domain)
    return out


def _normalize_url(value) -> str:
    """Lowercase scheme/host, drop fragment + tracking params + trailing slash.

    Byte-identical to search_pool._canonical_url; local stand-in until gate
    lands apps._lib.url.canonical_url (issue #151). Keep this body unchanged.
    """
    try:
        parts = urllib.parse.urlsplit(str(value or "").strip())
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https"):
            return ""
        host = (parts.hostname or "").lower().rstrip(".")
        if not host:
            return ""
        try:
            port = parts.port
        except ValueError:
            return ""
        path = (parts.path or "").rstrip("/")
        query_pairs = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
            if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
        ]
        query = urllib.parse.urlencode(query_pairs)
        netloc = host
        if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
            netloc = f"{host}:{port}"
        norm = f"{scheme}://{netloc}{path}"
        return f"{norm}?{query}" if query else norm
    except (ValueError, TypeError):
        return ""


def _registrable(host: str) -> str:
    """Approximate the registrable domain for the domain-dedupe key."""
    labels = [label for label in host.split(".") if label]
    if len(labels) <= 2:
        return ".".join(labels)
    two = ".".join(labels[-2:])
    if two in _MULTI_SUFFIXES and len(labels) >= 3:
        return ".".join(labels[-3:])
    return two


def _score(row: dict, trusted: list[str], reference: datetime.date, freshness_days: int) -> tuple[int, list[str]]:
    """Deterministic authority/freshness/completeness score with readable reasons."""
    score = 0
    reasons: list[str] = []
    host = row["host"]

    if row["scheme"] == "https":
        score += 2
        reasons.append("https")

    if host == "gov" or host.endswith(".gov"):
        score += 4
        reasons.append("gov domain")
    elif host == "edu" or host.endswith(".edu"):
        score += 3
        reasons.append("edu domain")
    elif host == "org" or host.endswith(".org"):
        score += 2
        reasons.append("org domain")

    for domain in trusted:
        if host == domain or host.endswith("." + domain):
            score += 3
            reasons.append(f"trusted:{domain}")
            break

    published = _parse_date(row.get("date"))
    if published is not None:
        score += 1
        reasons.append("has date")
        if freshness_days > 0:
            age = max(0, (reference - published).days)
            if age < freshness_days:
                credit = max(1, int(round(3.0 * (1.0 - age / float(freshness_days)))))
                score += credit
                reasons.append(f"fresh ({age}d)")
    if row.get("title"):
        score += 1
        reasons.append("has title")
    if row.get("snippet"):
        score += 1
        reasons.append("has snippet")

    return max(0, min(score, 30)), reasons


def _rank(
    sources: list,
    trusted: list[str],
    reference: datetime.date,
    freshness_days: int,
    max_sources: int,
    max_url_chars: int,
) -> tuple[list[dict], int, bool]:
    normalized: list[dict] = []
    url_truncated = False
    for item in sources[:_INPUT_CAP]:
        if not isinstance(item, dict):
            continue
        norm = _normalize_url(item.get("url"))
        if not norm:
            continue
        try:
            parts = urllib.parse.urlsplit(norm)
        except ValueError:
            continue
        host = (parts.hostname or "").lower()
        # Issue #417: `max_url_chars` is advertised as a URL cap but was only
        # applied to title/snippet. Cap the stored URL too so ranked rows,
        # tab params and every render stay bounded; fold into `truncated`.
        # URLs get a hard cut (no count suffix — it would overshoot the cap
        # and is not clickable prose anyway); `truncated` signals the cut.
        capped_url = norm if len(norm) <= max_url_chars else norm[:max_url_chars]
        if capped_url != norm:
            url_truncated = True
        normalized.append({
            "url": capped_url,
            "scheme": parts.scheme,
            "host": host,
            "domain": _registrable(host),
            "title": _cap(item.get("title"), max_url_chars),
            "snippet": _cap(item.get("snippet"), max_url_chars),
            "date": _cap(item.get("date"), _DATE_CHARS),
        })

    # 1. Collapse identical normalized URLs, merging any missing metadata.
    by_url: dict[str, dict] = {}
    order: list[dict] = []
    duplicates = 0
    for row in normalized:
        if row["url"] in by_url:
            first = by_url[row["url"]]
            for field in ("title", "snippet", "date"):
                if not first.get(field) and row.get(field):
                    first[field] = row[field]
            duplicates += 1
        else:
            by_url[row["url"]] = row
            order.append(row)

    for row in order:
        # Metadata may have been merged in during URL dedupe — score after.
        row["score"], row["reasons"] = _score(row, trusted, reference, freshness_days)

    # 2. Collapse repeated registrable domains; highest score survives (URL asc on ties).
    by_domain: dict[str, dict] = {}
    for row in order:
        domain = row["domain"]
        current = by_domain.get(domain)
        if current is None:
            by_domain[domain] = row
        else:
            duplicates += 1
            if (row["score"] > current["score"]) or (
                row["score"] == current["score"] and row["url"] < current["url"]
            ):
                by_domain[domain] = row

    ranked_rows = sorted(by_domain.values(), key=lambda r: (-r["score"], r["url"]))
    truncated = len(ranked_rows) > max_sources or len(sources) > _INPUT_CAP or url_truncated
    ranked_rows = ranked_rows[:max_sources]
    ranked = [
        {"url": r["url"], "domain": r["domain"], "score": r["score"], "reasons": r["reasons"]}
        for r in ranked_rows
    ]
    return ranked, duplicates, truncated


def _error(message: str) -> dict:
    return {
        "success": False,
        "ranked": [],
        "rank_count": 0,
        "duplicates": 0,
        "error": message,
        "past_action_summary": f"source_rank: error: {message}",
    }


def execute_source_rank(params: dict, config: Optional[dict] = None) -> dict:
    config = config if isinstance(config, dict) else {}
    max_sources = _coerce_int(
        params.get("max_sources", config.get("max_sources", _DEFAULT_MAX_SOURCES)),
        _DEFAULT_MAX_SOURCES, 1, _MAX_MAX_SOURCES,
    )
    max_url_chars = _coerce_int(
        config.get("max_url_chars", _DEFAULT_MAX_URL_CHARS),
        _DEFAULT_MAX_URL_CHARS, 1, _MAX_MAX_URL_CHARS,
    )
    freshness_days = _coerce_int(
        params.get("freshness_days", _DEFAULT_FRESHNESS_DAYS),
        _DEFAULT_FRESHNESS_DAYS, 0, _MAX_FRESHNESS_DAYS,
    )
    ref_raw = str(params.get("reference_date", _DEFAULT_REFERENCE_DATE) or _DEFAULT_REFERENCE_DATE).strip()
    reference = _parse_date(ref_raw)
    if reference is None:
        return _error(f"invalid reference_date: {ref_raw!r} (want YYYY-MM-DD)")

    trusted = _parse_trusted(params.get("trusted_domains", config.get("trusted_domains", "")))
    sources = params.get("sources")
    if not isinstance(sources, list) or not sources:
        return _error("sources must be a non-empty list of {url, title?, snippet?, date?} rows")

    ranked, duplicates, truncated = _rank(
        sources, trusted, reference, freshness_days, max_sources, max_url_chars
    )
    if not ranked:
        return _error("no valid http(s) sources survived normalization")

    best = ranked[0]
    return {
        "success": True,
        "ranked": ranked,
        "rank_count": len(ranked),
        "duplicates": duplicates,
        "best": best,
        "fetch_params": {"url": best["url"]},
        "truncated": truncated,
        "past_action_summary": (
            f"source_rank: ranked={len(ranked)} best={best['domain']} dup={duplicates}"
        ),
    }


def _render_rows(ranked: list[dict]) -> list[str]:
    lines: list[str] = []
    for index, row in enumerate(ranked, 1):
        reasons = ", ".join(row.get("reasons", [])) or "-"
        lines.append(f"  {index}. {row['domain']}  score={row['score']}  [{reasons}]")
        lines.append(f"      {row['url']}")
    return lines


def generate_source_rank_interface(
    params: dict, tab_label: Optional[str] = None
) -> str:
    ranked = params.get("ranked") if isinstance(params.get("ranked"), list) else []
    best = params.get("best") if isinstance(params.get("best"), dict) else None
    duplicates = _coerce_int(params.get("duplicates", 0), 0, 0, 10 ** 9)
    truncated = bool(params.get("truncated"))
    last_error = params.get("last_error") or ""

    result = None
    if ranked or last_error:
        result = {
            "success": not last_error,
            "ranked": ranked,
            "best": best,
            "duplicates": duplicates,
            "truncated": truncated,
            "error": last_error,
        }

    best_line = f"  Best: {best['domain']} score={best['score']}" if best else "  Best: (none)"
    fetch_line = f"  Fetch: {best['url']}" if best else "  Fetch: (none)"
    request_lines = [
        f"  Ranked: {len(ranked)}  duplicates={duplicates}",
        best_line,
        fetch_line,
    ]
    if truncated:
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(res: dict):
        rows_text, _tr, _lines, _chars = truncate_lines(
            "\n".join(_render_rows(res["ranked"][:3])), max_lines=_RANK_LINES
        )
        return rows_text.splitlines()

    rendered = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"sources": [{"url": "https://…", "date": "2026-…"}]}.',
    )
    out, _truncated, _lines, _chars = truncate_lines(rendered, max_lines=_INTERFACE_LINES)
    return out


def _app_config_from(params: dict, handler: Optional[AppHandler] = None) -> dict:
    config = params.get("_app_config")
    if isinstance(config, dict):
        return config
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


class SourceRankHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_source_rank_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        config = _app_config_from(params, self)
        result = execute_source_rank(params, config)

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "ranked": result.get("ranked", []),
                    "best": result.get("best"),
                    "duplicates": result.get("duplicates", 0),
                    "truncated": result.get("truncated", False),
                    "last_error": result.get("error", ""),
                    "agent_id": params.get("agent_id"),
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or "source_rank: rank"
