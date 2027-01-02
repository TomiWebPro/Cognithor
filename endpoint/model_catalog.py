"""What a provider has on offer, described so that a person can choose.

``provider_sync`` fills a provider with everything it finds. This module only
looks: it lists the offer with a short description, kind (chat, image, video
...), size class, price and popularity, and adds or removes single models.

Sources, in this order: OpenRouter's public list (it alone knows what is
popular), the live catalogs of ``provider_sync`` presets, models.dev, and for
any other OpenAI-compatible server its own ``/models``.
"""

from __future__ import annotations

import re
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from .light_model import model_maker, model_words, name_size
from .models import ProviderRecord
from .provider_sync import (
    CATALOG_ROUTES,
    MODELS_DEV_URL,
    PRESETS,
    _http_get_json,
    _normalise_live_cost,
    _num,
    fetch_provider_catalog,
    parse_models_dev_catalog,
)

OPENROUTER_URL = (
    "https://openrouter.ai/api/v1/models?output_modalities=all&sort=top-weekly"
)

MAX_MODELS = 2000
MAX_DESCRIPTION = 240
MAX_CHANGES = 500
_CACHE_SECONDS = 600.0
_TIMEOUT = 20.0

# Share of the price of the maker's dearest recent model from which one with a
# name that says nothing counts as a flagship.
_FLAGSHIP_SHARE = 0.6
_RECENT_DAYS = 300

Fetch = Callable[[str, Optional[dict], float], Any]

_cache: dict[str, tuple[float, Any]] = {}
_cache_lock = threading.Lock()


def _public_json(url: str, fetch: Optional[Fetch]) -> Any:
    """A public list, kept for a while: it is large and seldom changes."""
    if fetch is not None:
        return fetch(url, None, _TIMEOUT)
    with _cache_lock:
        kept = _cache.get(url)
        if kept and time.monotonic() - kept[0] < _CACHE_SECONDS:
            return kept[1]
    data = _http_get_json(url, None, _TIMEOUT)
    with _cache_lock:
        _cache[url] = (time.monotonic(), data)
    return data


def _host(url: str) -> str:
    return (urllib.parse.urlsplit(url or "").hostname or "").lower()


def is_local(record: ProviderRecord) -> bool:
    return _host(record.base_url) in ("localhost", "127.0.0.1", "::1")


def _shorten(text: Any) -> str:
    text = " ".join(str(text or "").split())
    # Links and code marks are written for a web page.
    text = re.sub(r"\[([^\]]+)\]\([^)\s]*\)", r"\1", text).replace("`", "")
    if len(text) <= MAX_DESCRIPTION:
        return text
    cut = text[:MAX_DESCRIPTION]
    end = cut.rfind(". ")
    return cut[: end + 1] if end > 60 else cut.rstrip() + "…"


def _kind(outputs: list[str], declared: Optional[str] = None) -> str:
    """Chat, image, video, audio, embedding or other."""
    known = {
        "image": "image", "video": "video", "speech": "audio",
        "transcription": "audio", "realtime": "audio", "audio": "audio",
        "embedding": "embedding", "embeddings": "embedding",
        "reranking": "embedding", "rerank": "embedding", "chat": "chat",
    }
    if declared:
        return known.get(declared, "other")
    for name in ("video", "image"):
        if name in outputs:
            return name
    if "text" in outputs or not outputs:
        return "chat"
    return next((known[o] for o in outputs if o in known), "other")


def _entry(model_id: str, **more: Any) -> dict[str, Any]:
    entry = {
        "id": model_id, "name": model_id, "description": "", "kind": "chat",
        "tier": None, "input": None, "output": None, "context": None,
        "released": None, "rank": None, "free": False, "open_weights": False,
        "temperature": None,
    }
    entry.update(more)
    return entry


def _openrouter(data: Any) -> list[dict[str, Any]]:
    models = []
    for raw in data.get("data") or []:
        model_id = str(raw.get("id") or "")
        # Batch variants answer hours later, which no agent can wait for.
        if not model_id or model_id.endswith(":batch"):
            continue
        outputs = [str(o) for o in (raw.get("architecture") or {}).get("output_modalities") or []]
        price = raw.get("pricing") or {}
        kind = _kind(outputs)
        name = str(raw.get("name") or model_id)
        created = _num(raw.get("created"))
        models.append(_entry(
            model_id,
            name=name.split(": ", 1)[-1],
            description=_shorten(raw.get("description")),
            kind=kind,
            input=_num(price.get("prompt")) * 1e6 if kind == "chat" else None,
            output=_num(price.get("completion")) * 1e6 if kind == "chat" else None,
            cache_read=_num(price.get("input_cache_read")) * 1e6,
            cache_write=_num(price.get("input_cache_write")) * 1e6,
            context=int(_num(raw.get("context_length"))) or None,
            max_output=int(_num((raw.get("top_provider") or {}).get("max_completion_tokens"))) or None,
            released=datetime.fromtimestamp(created, timezone.utc).date().isoformat()
            if created else None,
            rank=len(models) + 1,
            free=model_id.endswith(":free"),
            open_weights=bool(raw.get("is_open_weight")),
            temperature="temperature" in (raw.get("supported_parameters") or ["temperature"]),
        ))
    return models


def _models_dev_id(record: ProviderRecord, catalog: Any) -> Optional[str]:
    """The entry that describes this provider, by name or else by address."""
    if not isinstance(catalog, dict):
        return None
    if record.name in catalog:
        return record.name
    base = (record.base_url or "").rstrip("/")
    for provider_id, routes in CATALOG_ROUTES.items():
        if provider_id in catalog and any(url == base for _, url in routes):
            return provider_id
    for provider_id, entry in catalog.items():
        if isinstance(entry, dict) and str(entry.get("api") or "").rstrip("/") == base:
            return provider_id
    return None


def _models_dev(catalog: dict, provider_id: str) -> list[dict[str, Any]]:
    models = []
    for model_id, raw in ((catalog.get(provider_id) or {}).get("models") or {}).items():
        if not isinstance(raw, dict):
            continue
        outputs = [str(o) for o in (raw.get("modalities") or {}).get("output") or []]
        limit = raw.get("limit") if isinstance(raw.get("limit"), dict) else {}
        kind = _kind(outputs, raw.get("type"))
        # An embedding model of an older entry says so only in its name.
        if kind == "chat" and model_words(str(model_id)) & {"embed", "embedding", "embeddings"}:
            kind = "embedding"
        cost = _normalise_live_cost(raw.get("cost"))
        known = isinstance(raw.get("cost"), dict)
        models.append(_entry(
            str(model_id),
            name=str(raw.get("name") or model_id),
            description=_shorten(raw.get("description")),
            kind=kind,
            input=cost["input"] if known else None,
            output=cost["output"] if known else None,
            cache_read=cost["cache_read"],
            cache_write=cost["cache_write"],
            context=int(_num(limit.get("context"))) or None,
            max_output=int(_num(limit.get("output"))) or None,
            released=str(raw.get("release_date") or "") or None,
            free=known and not cost["input"] and not cost["output"],
            open_weights=bool(raw.get("open_weights")),
            temperature=raw.get("temperature"),
        ))
    return models


def _own_list(record: ProviderRecord, fetch: Optional[Fetch]) -> list[dict[str, Any]]:
    """Asks the server itself, as OpenAI-compatible ones answer ``/models``.

    A provider that talks to Ollama in its own way lists them elsewhere.
    """
    headers = {
        str(k): str(v) for k, v in (record.headers_template or {}).items()
    }
    if record.api_key and record.auth_type == "bearer":
        headers["Authorization"] = f"Bearer {record.api_key}"
    elif record.api_key and record.auth_type == "header" and record.auth_header_name:
        headers[record.auth_header_name] = record.api_key
    native = (record.endpoint_path or "").startswith("/api/")
    url = (record.base_url or "").rstrip("/") + ("/api/tags" if native else "/models")
    data = (fetch or _http_get_json)(url, headers, _TIMEOUT)
    raw = data.get("models" if native else "data") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        raise ValueError(f"Provider '{record.name}' does not list its models")
    local = is_local(record)
    models = []
    for item in raw:
        model_id = str(item.get("name" if native else "id") or "") if isinstance(item, dict) else ""
        if model_id:
            embeds = model_words(model_id) & {"embed", "embedding", "embeddings", "bge"}
            models.append(_entry(
                model_id,
                kind="embedding" if embeds else "chat",
                input=0.0 if local else None,
                output=0.0 if local else None,
                free=local,
            ))
    return models


def _with_tiers(models: list[dict[str, Any]]) -> None:
    """Sorts chat models into flagship, second, flash and flash-lite.

    The name decides. Where it says nothing, the price does, against the
    dearest recent model of the same maker.
    """
    today = datetime.now(timezone.utc).date()

    def recent(model: dict) -> bool:
        try:
            age = today - datetime.fromisoformat(model["released"]).date()
        except (TypeError, ValueError):
            return False
        return age.days <= _RECENT_DAYS

    chat = [m for m in models if m["kind"] == "chat"]
    dearest: dict[str, float] = {}
    for m in chat:
        # Special editions cost many times what the maker's best model does.
        if recent(m) and m["output"] and not model_words(m["id"]) & {"cyber", "legal"}:
            maker = model_maker(m["id"])
            dearest[maker] = max(dearest.get(maker, 0.0), m["output"])
    names = ("flash-lite", "flash", "second", "flagship")
    for m in chat:
        size = name_size(m["id"])
        if size is None:
            top = dearest.get(model_maker(m["id"]))
            size = 3 if top and m["output"] and m["output"] >= top * _FLAGSHIP_SHARE else 2
        m["tier"] = names[size]


def _offer(
    record: ProviderRecord, fetch: Optional[Fetch], plan: Optional[list[dict[str, Any]]] = None
) -> tuple[list[dict[str, Any]], dict[str, dict], str]:
    """The offer, the wire routes of models that need their own, the source."""
    if plan is not None:
        return [_entry(m["id"], **{k: v for k, v in m.items() if k != "id"}) for m in plan], {}, "plan"
    if _host(record.base_url) == "openrouter.ai":
        data = _public_json(OPENROUTER_URL, fetch)
        models = _openrouter(data if isinstance(data, dict) else {})
        if models:
            return models, {}, "openrouter"
    if is_local(record):
        return _own_list(record, fetch), {}, "local"

    if record.name in PRESETS:
        parsed, _ = fetch_provider_catalog(record, fetch_json=fetch)
        try:
            described = {
                m["id"]: m for m in _models_dev(
                    _public_json(MODELS_DEV_URL, fetch),
                    PRESETS[record.name]["pricing_provider"],
                )
            }
        except Exception:  # Only the descriptions are missing then.
            described = {}
        models = []
        for model_id in parsed["models"]:
            price = parsed["model_pricing"].get(model_id) or {}
            entry = described.get(model_id) or _entry(model_id)
            entry.update({k: v for k, v in price.items() if k in entry and v})
            models.append(entry)
        return models, parsed["model_routes"], "live"

    catalog = _public_json(MODELS_DEV_URL, fetch)
    provider_id = _models_dev_id(record, catalog)
    if provider_id is None:
        return _own_list(record, fetch), {}, "provider"
    spoken = parse_models_dev_catalog(
        catalog, provider_id, default_base_url=(record.base_url or "").rstrip("/") or None,
    ) or {"models": {}, "model_routes": {}}
    models = _models_dev(catalog, provider_id)
    for m in models:
        # Some models of a provider need a protocol Cognithor does not speak.
        m["usable"] = m["id"] in spoken["models"]
    return models, spoken["model_routes"], "models.dev"


def provider_offer(
    record: ProviderRecord,
    fetch: Optional[Fetch] = None,
    plan: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Everything ``record`` offers, without storing anything.

    ``plan`` is the list of a provider that runs on the user's subscription.
    Agents talk in text, so only chat models are ``usable``; the others are
    listed to be looked up.
    """
    models, _, source = _offer(record, fetch, plan)
    models = models[:MAX_MODELS]
    _with_tiers(models)
    have = {**{v: k for k, v in record.models.items()}, **{k: k for k in record.models}}
    for m in models:
        m["added"] = m["id"] in have
        m["usable"] = m["kind"] == "chat" and m.get("usable", True)
    return {"provider": record.name, "source": source, "models": models}


def change_models(
    record: ProviderRecord,
    add: list[str],
    remove: list[str],
    fetch: Optional[Fetch] = None,
    plan: Optional[list[dict[str, Any]]] = None,
) -> dict[str, list[str]]:
    """Adds and removes single models of ``record`` in place.

    Everything else about the provider stays as it is. What is added brings its
    price and wire route along.
    """
    if len(add) + len(remove) > MAX_CHANGES:
        raise ValueError(f"At most {MAX_CHANGES} models can be changed at once")
    unknown = [m for m in remove if m not in record.models]
    if unknown:
        raise ValueError(f"Model '{unknown[0]}' is not part of '{record.name}'")
    added = []
    if add:
        models, routes, _ = _offer(record, fetch, plan)
        offer = {m["id"]: m for m in models}
        for model_id in add:
            entry = offer.get(model_id)
            if entry is None:
                raise ValueError(f"'{record.name}' does not offer '{model_id}'")
            if entry["kind"] != "chat" or not entry.get("usable", True):
                raise ValueError(f"Agents cannot talk to '{model_id}'")
            if model_id in record.models:
                continue
            record.models[model_id] = model_id
            price = {
                key: entry.get(key) for key in ("context", "max_output") if entry.get(key)
            }
            if entry["input"] is not None:
                price.update(
                    input=entry["input"], output=entry["output"] or 0.0,
                    cache_read=entry.get("cache_read") or 0.0,
                    cache_write=entry.get("cache_write") or 0.0,
                )
            if entry["temperature"] is False:
                price["temperature"] = False
            if model_id in routes:
                record.model_routes[model_id] = routes[model_id]
            record.model_pricing[model_id] = {"name": entry["name"], **price}
            added.append(model_id)
    for model_id in remove:
        for kept in (
            record.models, record.active_models, record.model_pricing, record.model_routes,
        ):
            (kept or {}).pop(model_id, None)
    return {"added": added, "removed": list(remove)}
