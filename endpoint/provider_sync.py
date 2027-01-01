"""Model + pricing sync for built-in API-key providers.

OpenCode and Command Code expose live model catalogs. OpenCode's catalog
carries per-model pricing inline; Command Code's catalog does not, so prices
are joined from models.dev (``commandcode`` first, then a global id lookup).

Paste an API key in the CLI (or call ``sync_provider_models``) and the provider
row gets its models, USD-per-1M-token prices and per-model wire protocols
(chat-completions / responses / messages) filled in automatically.
"""

from __future__ import annotations

import math
import uuid
from typing import Any, Callable, Optional

from .models import ProviderRecord
from .providers import DEFAULT_BODY_TEMPLATE

MODELS_DEV_URL = "https://models.dev/api.json"

_OPENAI_CHAT_PATHS = {
    "chat-completions": "/chat/completions",
    "responses": "/responses",
    "messages": "/messages",
}

# Built-in presets. Only ``opencode`` and ``commandcode`` are seeded into a
# fresh database; ``opencode-go`` is available through "Quick add provider".
PRESETS: dict[str, dict[str, Any]] = {
    "opencode": {
        "label": "OpenCode",
        "description": "OpenCode Models (pay-as-you-go, opencode.ai)",
        "key_hint": "OpenCode API key (opencode.ai → Console → API keys)",
        "base_url": "https://opencode.ai/inference/openai/v1",
        "endpoint_path": "/chat/completions",
        "auth_type": "bearer",
        "body_template": DEFAULT_BODY_TEMPLATE,
        "response_content_path": "choices.0.message.content",
        "response_usage_input_path": "usage.prompt_tokens",
        "response_usage_output_path": "usage.completion_tokens",
        "response_usage_cost_path": "usage.cost",
        "catalog_url": "https://opencode.ai/inference/v1/models",
        "pricing_provider": "opencode",
        "catalog_format": "opencode",
        "seeded": True,
    },
    "opencode-go": {
        "label": "OpenCode Go",
        "description": "OpenCode Go subscription models (opencode.ai Go)",
        "key_hint": "OpenCode API key (opencode.ai → Console → API keys)",
        "base_url": "https://opencode.ai/inference/go/openai/v1",
        "endpoint_path": "/chat/completions",
        "auth_type": "bearer",
        "body_template": DEFAULT_BODY_TEMPLATE,
        "response_content_path": "choices.0.message.content",
        "response_usage_input_path": "usage.prompt_tokens",
        "response_usage_output_path": "usage.completion_tokens",
        "response_usage_cost_path": "usage.cost",
        "catalog_url": "https://opencode.ai/inference/go/v1/models",
        "pricing_provider": "opencode-go",
        "catalog_format": "opencode",
        "seeded": False,
    },
    "commandcode": {
        "label": "Command Code",
        "description": "Command Code Provider API (api.commandcode.ai)",
        "key_hint": "Command Code API key (commandcode.ai → Studio → API keys)",
        "base_url": "https://api.commandcode.ai/provider/v1",
        "endpoint_path": "/chat/completions",
        "auth_type": "bearer",
        "body_template": DEFAULT_BODY_TEMPLATE,
        "response_content_path": "choices.0.message.content",
        "response_usage_input_path": "usage.prompt_tokens",
        "response_usage_output_path": "usage.completion_tokens",
        "response_usage_cost_path": None,
        "catalog_url": "https://api.commandcode.ai/provider/v1/models",
        "pricing_provider": "commandcode",
        "catalog_format": "commandcode",
        "needs_session_id": True,
        "seeded": True,
    },
}

SYNCABLE_PROVIDERS = frozenset(PRESETS)


def is_syncable(name: str) -> bool:
    return name in PRESETS


def preset_catalog() -> list[dict[str, Any]]:
    """Return lightweight preset descriptions for UIs."""
    return [
        {"name": name, "label": p["label"], "description": p["description"],
         "key_hint": p["key_hint"], "seeded": p.get("seeded", False)}
        for name, p in PRESETS.items()
    ]


def _num(value: Any) -> float:
    if isinstance(value, bool) or value is None:
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(number) or number < 0:
        return 0.0
    return number


def _empty_price() -> dict[str, float]:
    return {"input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_write": 0.0}


def _normalise_live_cost(cost: Any) -> dict[str, float]:
    """Parse OpenCode's nested cost object: cost.text.input.price etc."""
    price = _empty_price()
    if not isinstance(cost, dict):
        return price
    text = cost.get("text")
    if isinstance(text, dict):
        src_in = text.get("input")
        if isinstance(src_in, dict):
            price["input"] = _num(src_in.get("price"))
            cache = src_in.get("cache")
            if isinstance(cache, dict):
                price["cache_read"] = _num(cache.get("read"))
                price["cache_write"] = _num(cache.get("write"))
        else:
            price["input"] = _num(src_in)
        src_out = text.get("output")
        if isinstance(src_out, dict):
            price["output"] = _num(src_out.get("price"))
        else:
            price["output"] = _num(src_out)
        return price
    # Already-flat shape (some catalog versions / models.dev).
    price["input"] = _num(cost.get("input"))
    price["output"] = _num(cost.get("output"))
    price["cache_read"] = _num(cost.get("cache_read"))
    price["cache_write"] = _num(cost.get("cache_write"))
    return price


def _has_cost(cost: Any) -> bool:
    if not isinstance(cost, dict) or not cost:
        return False
    text = cost.get("text")
    if isinstance(text, dict):
        return "input" in text or "output" in text
    return any(k in cost for k in ("input", "output", "cache_read", "cache_write"))


def parse_models_dev(data: Any, provider_id: str) -> dict[str, dict]:
    """Extract ``{model_id: price_entry}`` for one models.dev provider."""
    result: dict[str, dict] = {}
    if not isinstance(data, dict):
        return result
    provider = data.get(provider_id)
    if not isinstance(provider, dict):
        return result
    models = provider.get("models")
    if not isinstance(models, dict):
        return result
    for model_id, model in models.items():
        if not isinstance(model, dict):
            continue
        entry = _normalise_live_cost(model.get("cost"))
        entry["name"] = model.get("name") or model_id
        limit = model.get("limit")
        if isinstance(limit, dict) and limit.get("context"):
            entry["context"] = int(_num(limit.get("context")))
        result[str(model_id)] = entry
    return result


def _global_price_index(models_dev: Any) -> tuple[dict[str, dict], dict[str, dict]]:
    """Index models.dev by exact model id and by id suffix (vendor/model)."""
    exact: dict[str, dict] = {}
    suffix: dict[str, dict] = {}
    if not isinstance(models_dev, dict):
        return exact, suffix
    for provider in models_dev.values():
        if not isinstance(provider, dict):
            continue
        models = provider.get("models")
        if not isinstance(models, dict):
            continue
        for model_id, model in models.items():
            if not isinstance(model, dict) or not _has_cost(model.get("cost")):
                continue
            entry = _normalise_live_cost(model.get("cost"))
            entry["name"] = model.get("name") or model_id
            limit = model.get("limit")
            if isinstance(limit, dict) and limit.get("context"):
                entry["context"] = int(_num(limit.get("context")))
            mid = str(model_id)
            exact.setdefault(mid, entry)
            if "/" in mid:
                suffix.setdefault(mid.split("/", 1)[1].lower(), entry)
    return exact, suffix


def parse_opencode_catalog(
    data: Any,
    default_base_url: str,
    models_dev_provider: Optional[dict[str, dict]] = None,
) -> dict[str, dict]:
    """Turn an OpenCode inference model list into models/pricing/routes."""
    items = data.get("data") if isinstance(data, dict) else data
    models: dict[str, str] = {}
    pricing: dict[str, dict] = {}
    routes: dict[str, dict] = {}
    md = models_dev_provider or {}
    if not isinstance(items, list):
        return {"models": models, "model_pricing": pricing, "model_routes": routes}

    default_base = (default_base_url or "").rstrip("/")
    for m in items:
        if not isinstance(m, dict):
            continue
        model_id = m.get("id")
        if not model_id:
            continue
        model_type = m.get("type")
        if model_type not in (None, "chat"):
            continue
        api = m.get("api")
        if not isinstance(api, dict):
            continue
        chosen = None
        for protocol, path in _OPENAI_CHAT_PATHS.items():
            block = api.get(protocol)
            if isinstance(block, dict):
                base = (block.get("base_url") or default_base_url or "").rstrip("/")
                chosen = (protocol, path, base)
                break
        if chosen is None:
            continue
        protocol, path, base = chosen
        mid = str(model_id)
        models[mid] = mid

        entry: dict
        if _has_cost(m.get("cost")):
            entry = _normalise_live_cost(m.get("cost"))
        else:
            entry = {k: _num(md.get(mid, {}).get(k)) for k in ("input", "output", "cache_read", "cache_write")}
        entry["name"] = m.get("name") or md.get(mid, {}).get("name") or mid
        limit = m.get("limit")
        if isinstance(limit, dict) and limit.get("context"):
            entry["context"] = int(_num(limit.get("context")))
        elif md.get(mid, {}).get("context"):
            entry["context"] = int(_num(md[mid]["context"]))
        pricing[mid] = entry

        if protocol != "chat-completions" or base != default_base:
            routes[mid] = {"protocol": protocol, "base_url": base, "endpoint_path": path}

    return {"models": models, "model_pricing": pricing, "model_routes": routes}


def parse_commandcode_catalog(
    data: Any,
    models_dev: Any = None,
) -> dict[str, dict]:
    """Turn Command Code's model list + models.dev pricing into a catalog."""
    items = data.get("data") if isinstance(data, dict) else data
    models: dict[str, str] = {}
    pricing: dict[str, dict] = {}
    routes: dict[str, dict] = {}
    md_provider = parse_models_dev(models_dev, "commandcode") if models_dev else {}
    exact, suffix = _global_price_index(models_dev) if models_dev else ({}, {})
    if not isinstance(items, list):
        return {"models": models, "model_pricing": pricing, "model_routes": routes}

    for m in items:
        if not isinstance(m, dict):
            continue
        model_id = m.get("id")
        if not model_id:
            continue
        mid = str(model_id)
        endpoints = [str(e).lower() for e in (m.get("supported_endpoints") or [])]
        protocol = None
        path = None
        if any(e.endswith("/chat/completions") for e in endpoints):
            protocol, path = "chat-completions", "/chat/completions"
        elif any(e.endswith("/messages") for e in endpoints):
            protocol, path = "messages", "/messages"
        elif any(e.endswith("/responses") for e in endpoints):
            protocol, path = "responses", "/responses"
        if protocol is None:
            continue
        models[mid] = mid

        fallback = md_provider.get(mid)
        if not fallback or not _has_cost(fallback):
            fallback = exact.get(mid) or suffix.get(mid.lower())
            if not fallback and "/" in mid:
                fallback = suffix.get(mid.split("/", 1)[1].lower())
        entry = {k: _num((fallback or {}).get(k)) for k in ("input", "output", "cache_read", "cache_write")}
        entry["name"] = m.get("name") or (fallback or {}).get("name") or mid
        context = m.get("context_length") or (fallback or {}).get("context")
        if context:
            entry["context"] = int(_num(context))
        pricing[mid] = entry

        if protocol != "chat-completions":
            routes[mid] = {"protocol": protocol, "endpoint_path": path}

    return {"models": models, "model_pricing": pricing, "model_routes": routes}


def _http_get_json(url: str, headers: Optional[dict] = None, timeout: float = 30.0) -> Any:
    import httpx

    request_headers = {"Accept": "application/json", "User-Agent": "cognithor-provider-sync/1.0"}
    if headers:
        request_headers.update(headers)
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        response = client.get(url, headers=request_headers)
        response.raise_for_status()
        return response.json()


def apply_preset(record: ProviderRecord, preset_name: Optional[str] = None) -> dict:
    """Fill canonical connection settings for a preset onto ``record``."""
    key = preset_name or record.name
    preset = PRESETS.get(key)
    if preset is None:
        raise ValueError(f"Provider '{key}' has no auto-sync preset")
    record.base_url = preset["base_url"]
    record.endpoint_path = preset["endpoint_path"]
    record.auth_type = preset["auth_type"]
    record.body_template = preset["body_template"]
    record.response_content_path = preset["response_content_path"]
    record.response_usage_input_path = preset["response_usage_input_path"]
    record.response_usage_output_path = preset["response_usage_output_path"]
    record.response_usage_cost_path = preset["response_usage_cost_path"]
    headers = dict(record.headers_template or {})
    if preset.get("needs_session_id") and not headers.get("CommandCode-Session-Id"):
        headers["CommandCode-Session-Id"] = str(uuid.uuid4())
    record.headers_template = headers
    return preset


def sync_provider_models(
    record: ProviderRecord,
    api_key: Optional[str] = None,
    *,
    preset_name: Optional[str] = None,
    fetch_json: Optional[Callable[[str, Optional[dict], float], Any]] = None,
    timeout: float = 30.0,
) -> dict:
    """Fetch models + pricing for a preset provider and update ``record``.

    Returns a summary: ``{"provider", "models", "priced", "routes", "sample"}``.
    Raises ValueError for unknown presets / missing keys; network errors
    propagate so the caller can show them.
    """
    fetcher = fetch_json or _http_get_json
    key = preset_name or record.name
    preset = apply_preset(record, key)
    api_key = api_key or record.api_key
    if not api_key:
        raise ValueError(f"{preset['label']} API key is required to sync models")

    auth_headers = {"Authorization": f"Bearer {api_key}"}
    catalog = fetcher(preset["catalog_url"], auth_headers, timeout)

    if preset.get("catalog_format") == "commandcode":
        models_dev = fetcher(MODELS_DEV_URL, None, timeout)
        parsed = parse_commandcode_catalog(catalog, models_dev)
    else:
        parsed = parse_opencode_catalog(catalog, preset["base_url"])

    if not parsed["models"]:
        raise ValueError(
            f"{preset['label']} returned no usable chat models — check the API key / subscription"
        )

    record.models = parsed["models"]
    record.model_pricing = parsed["model_pricing"]
    record.model_routes = parsed["model_routes"]
    # Keep only active flags for models that still exist.
    if record.active_models:
        record.active_models = {
            name: flag for name, flag in record.active_models.items()
            if name in record.models
        }

    priced = sum(
        1 for p in record.model_pricing.values()
        if _num(p.get("input")) > 0 or _num(p.get("output")) > 0
    )
    sample = []
    for model_id in list(record.models)[:8]:
        p = record.model_pricing.get(model_id, {})
        sample.append({
            "id": model_id,
            "name": p.get("name", model_id),
            "input": p.get("input", 0.0),
            "output": p.get("output", 0.0),
            "protocol": record.model_routes.get(model_id, {}).get("protocol", "chat-completions"),
        })
    return {
        "provider": record.name,
        "label": preset["label"],
        "models": len(record.models),
        "priced": priced,
        "routes": len(record.model_routes),
        "sample": sample,
    }
