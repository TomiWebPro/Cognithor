"""Model + pricing sync for API-key providers.

Two sync paths are supported:

* Live API catalogs for providers that expose one (OpenCode, OpenCode Go,
  Command Code). OpenCode's catalog carries per-model pricing inline; Command
  Code's catalog does not, so prices are joined from models.dev.
* The public models.dev catalog for every other provider (``deepseek``,
  ``groq``, ``xai``, ``openrouter``, ...). One catalog entry supplies the base
  URL, API-key environment variable names, models, per-model pricing and
  protocol routes. This is the same catalog OpenCode builds its provider list
  from; the fixed base URLs for providers that models.dev leaves without an
  ``api`` field are adapted from OpenCode's MIT-licensed
  ``packages/ai/script/catalog.ts`` (see THIRD_PARTY_NOTICES.md).

Paste an API key in the CLI (or call ``sync_provider_models``) and the provider
row gets its models, USD-per-1M-token prices and per-model wire protocols
(chat-completions / responses / messages) filled in automatically.
"""

from __future__ import annotations

import math
import re
import uuid
from typing import Any, Callable, Optional

from .models import ProviderRecord
from .providers import DEFAULT_BODY_TEMPLATE, endpoint_protocol

MODELS_DEV_URL = "https://models.dev/api.json"

_OPENAI_CHAT_PATHS = {
    "chat-completions": "/chat/completions",
    "responses": "/responses",
    "messages": "/messages",
}

_PROTOCOL_ENDPOINTS = dict(_OPENAI_CHAT_PATHS)

# Fixed routes for models.dev providers that do not carry a usable ``api``
# base URL, adapted from OpenCode's packages/ai/script/catalog.ts (MIT).
# Only protocols Cognithor can speak are kept: chat-completions, responses
# and messages. URLs with template variables (Vertex/Cloudflare) are omitted.
CATALOG_ROUTES: dict[str, tuple[tuple[str, str], ...]] = {
    "anthropic": (("messages", "https://api.anthropic.com/v1"),),
    "baseten": (("chat-completions", "https://inference.baseten.co/v1"),),
    "cerebras": (("chat-completions", "https://api.cerebras.ai/v1"),),
    "cohere": (("chat-completions", "https://api.cohere.ai/compatibility/v1"),),
    "deepinfra": (("chat-completions", "https://api.deepinfra.com/v1/openai"),),
    "deepseek": (("chat-completions", "https://api.deepseek.com"),),
    "digitalocean": (
        ("chat-completions", "https://inference.do-ai.run/v1"),
        ("responses", "https://inference.do-ai.run/v1"),
    ),
    "fireworks": (("chat-completions", "https://api.fireworks.ai/inference/v1"),),
    "groq": (("chat-completions", "https://api.groq.com/openai/v1"),),
    "meta": (
        ("responses", "https://api.meta.ai/v1"),
        ("chat-completions", "https://api.meta.ai/v1"),
        ("messages", "https://api.meta.ai/v1"),
    ),
    "minimax": (
        ("messages", "https://api.minimax.io/anthropic/v1"),
        ("chat-completions", "https://api.minimax.io/v1"),
        ("responses", "https://api.minimax.io/v1"),
    ),
    "moonshot": (
        ("chat-completions", "https://api.moonshot.ai/v1"),
        ("messages", "https://api.moonshot.ai/anthropic/v1"),
        ("responses", "https://api.moonshot.ai/v1"),
    ),
    "openai": (
        ("responses", "https://api.openai.com/v1"),
        ("chat-completions", "https://api.openai.com/v1"),
    ),
    "opencode": (
        ("messages", "https://opencode.ai/inference/anthropic/v1"),
        ("responses", "https://opencode.ai/inference/openai/v1"),
    ),
    "openrouter": (
        ("chat-completions", "https://openrouter.ai/api/v1"),
        ("responses", "https://openrouter.ai/api/v1"),
    ),
    "togetherai": (("chat-completions", "https://api.together.xyz/v1"),),
    "venice": (
        ("chat-completions", "https://api.venice.ai/api/v1"),
        ("responses", "https://api.venice.ai/api/v1"),
    ),
    "vercel-ai-gateway": (
        ("chat-completions", "https://ai-gateway.vercel.sh/v1"),
        ("messages", "https://ai-gateway.vercel.sh/v1"),
        ("responses", "https://ai-gateway.vercel.sh/v1"),
    ),
    "xai": (
        ("responses", "https://api.x.ai/v1"),
        ("chat-completions", "https://api.x.ai/v1"),
    ),
    "zai": (("chat-completions", "https://api.z.ai/api/paas/v4"),),
    "zai-coding-plan": (
        ("messages", "https://api.z.ai/api/anthropic/v1"),
        ("responses", "https://api.z.ai/api/v1"),
    ),
}

# models.dev provider ids that differ from OpenCode's provider module name.
_CATALOG_ALIASES = {"vercel": "vercel-ai-gateway"}

# models.dev v1 ``npm`` values grouped by the wire protocol Cognithor speaks.
_MESSAGES_NPM = frozenset({"@ai-sdk/anthropic", "@ai-sdk/google-vertex/anthropic"})
_CHAT_NPM = frozenset({
    "@ai-sdk/openai-compatible",
    "@openrouter/ai-sdk-provider",
    "@ai-sdk/groq",
    "@ai-sdk/cerebras",
    "@ai-sdk/deepinfra",
    "@ai-sdk/togetherai",
    "@ai-sdk/cohere",
})
_RESPONSES_NPM = frozenset({"@ai-sdk/openai", "@ai-sdk/azure", "@ai-sdk/xai"})

# Built-in live-catalog presets. Only ``opencode`` and ``commandcode`` are
# seeded into a fresh database; ``opencode-go`` is available via the catalog.
# Every other provider is synced through models.dev (see below).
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
        "session_header": "x-opencode-session",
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
    """Statically known auto-sync providers (live presets + routed catalog entries)."""
    return name in PRESETS or name in CATALOG_ROUTES or name in _CATALOG_ALIASES


def preset_catalog() -> list[dict[str, Any]]:
    """Return lightweight preset descriptions for UIs."""
    return [
        {"name": name, "label": p["label"], "description": p["description"],
         "key_hint": p["key_hint"], "seeded": p.get("seeded", False)}
        for name, p in PRESETS.items()
    ]


def _clean_base_url(value: Any) -> Optional[str]:
    """Return a usable fixed base URL, or None for templates / non-HTTP URLs."""
    if not isinstance(value, str):
        return None
    url = value.strip()
    if not url or "${" in url:
        return None
    lower = url.lower()
    if not (
        lower.startswith("https://")
        or lower.startswith("http://127.0.0.1")
        or lower.startswith("http://localhost")
    ):
        return None
    return url.rstrip("/")


def _table_route(provider_id: str, protocol: Optional[str] = None) -> Optional[tuple[str, str]]:
    routes = CATALOG_ROUTES.get(provider_id)
    if not routes:
        alias = _CATALOG_ALIASES.get(provider_id)
        routes = CATALOG_ROUTES.get(alias, ()) if alias else ()
    if not routes:
        return None
    if protocol:
        for proto, url in routes:
            if proto == protocol:
                return proto, url
        return None
    # Prefer the most widely supported wire protocol first.
    for preferred in ("chat-completions", "messages", "responses"):
        for proto, url in routes:
            if proto == preferred:
                return proto, url
    return None


def catalog_provider_spec(provider_id: str, models_dev: Any) -> Optional[dict[str, Any]]:
    """Describe how to reach a models.dev provider with Cognithor's HTTP client.

    Returns None for providers that need an SDK/protocol Cognithor does not
    speak (Google generateContent, Bedrock SigV4, Azure deployments, templates).
    """
    if not isinstance(models_dev, dict):
        return None
    provider = models_dev.get(provider_id)
    if not isinstance(provider, dict):
        return None
    npm = str(provider.get("npm") or "")
    api = _clean_base_url(provider.get("api"))
    protocol = None
    base = None
    if npm in _MESSAGES_NPM and api:
        protocol, base = "messages", api
    elif npm in _CHAT_NPM and api:
        protocol, base = "chat-completions", api
    else:
        fallback = _table_route(provider_id)
        if fallback:
            protocol, base = fallback
    if not protocol or not base:
        return None
    env = [str(e) for e in (provider.get("env") or []) if isinstance(e, str) and e.strip()]
    raw_models = provider.get("models")
    return {
        "id": provider_id,
        "label": str(provider.get("name") or provider_id),
        "base_url": base,
        "protocol": protocol,
        "endpoint_path": _PROTOCOL_ENDPOINTS[protocol],
        "env": env,
        "docs": provider.get("doc") if isinstance(provider.get("doc"), str) else None,
        "auth_type": "header" if protocol == "messages" else "bearer",
        "auth_header_name": "x-api-key" if protocol == "messages" else None,
        "headers_template": {"anthropic-version": "2023-06-01"} if protocol == "messages" else {},
        "models_count": len(raw_models) if isinstance(raw_models, dict) else 0,
    }


def catalog_providers(models_dev: Any) -> list[dict[str, Any]]:
    """All models.dev providers Cognithor can configure, sorted by name."""
    if not isinstance(models_dev, dict):
        return []
    specs = []
    for provider_id in models_dev:
        spec = catalog_provider_spec(provider_id, models_dev)
        if spec is not None:
            specs.append(spec)
    specs.sort(key=lambda s: (s["label"].lower(), s["id"]))
    return specs


def _catalog_tokens(text: str) -> list[str]:
    return [token for token in re.split(r"[^a-z0-9]+", text.lower()) if token]


def _catalog_term_score(term: str, spec: dict[str, Any]) -> Optional[int]:
    """Relevance tier for one search term: 0 = starts the name, 1 = word start, 2 = substring."""
    provider_id = str(spec.get("id") or "").lower()
    label = str(spec.get("label") or "").lower()
    if provider_id.startswith(term) or label.startswith(term):
        return 0
    if any(
        token.startswith(term)
        for token in _catalog_tokens(provider_id) + _catalog_tokens(label)
    ):
        return 1
    if term in provider_id or term in label:
        return 2
    return None


def rank_catalog_providers(
    specs: list[dict[str, Any]], query: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return ``(matches, others)`` with every provider kept.

    Matches are ordered by relevance: providers whose name/id starts with the
    query come first, then word-start matches, then providers that merely
    contain the query (e.g. SubQ for "q" ranks below QiHang). The remaining
    providers follow in their original order instead of disappearing.
    """
    terms = [term for term in str(query or "").strip().lower().split() if term]
    if not terms:
        return list(specs), []
    scored: list[tuple[int, int, dict[str, Any]]] = []
    others: list[dict[str, Any]] = []
    for index, spec in enumerate(specs):
        total = 0
        for term in terms:
            score = _catalog_term_score(term, spec)
            if score is None:
                break
            total += score
        else:
            scored.append((total, index, spec))
            continue
        others.append(spec)
    scored.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in scored], others


def search_catalog_providers(specs: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """Matching catalog specs ordered by relevance (prefix first, substring last)."""
    matches, _ = rank_catalog_providers(specs, query)
    return matches


def fetch_models_dev(
    fetch_json: Optional[Callable[[str, Optional[dict], float], Any]] = None,
    timeout: float = 30.0,
) -> Any:
    """Fetch the public models.dev catalog (no API key required)."""
    fetcher = fetch_json or _http_get_json
    return fetcher(MODELS_DEV_URL, None, timeout)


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


def _apply_limit_metadata(entry: dict, limit: Any) -> None:
    """Copy context window / max output tokens from a catalog limit object."""
    if not isinstance(limit, dict):
        return
    if limit.get("context"):
        entry["context"] = int(_num(limit.get("context")))
    if limit.get("output"):
        entry["max_output"] = int(_num(limit.get("output")))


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
        _apply_limit_metadata(entry, model.get("limit"))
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
            _apply_limit_metadata(entry, model.get("limit"))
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
        _apply_limit_metadata(entry, m.get("limit"))
        if "context" not in entry and md.get(mid, {}).get("context"):
            entry["context"] = int(_num(md[mid]["context"]))
        if "max_output" not in entry and md.get(mid, {}).get("max_output"):
            entry["max_output"] = int(_num(md[mid]["max_output"]))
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


def _resolve_model_route(
    provider_id: str,
    provider: dict,
    model: dict,
    default_base: str,
    default_protocol: str,
) -> Optional[tuple[str, str]]:
    """Pick the wire protocol + base URL for one models.dev model entry."""
    provider_npm = str(provider.get("npm") or "")
    over = model.get("provider") if isinstance(model.get("provider"), dict) else {}
    over_npm = over.get("npm") if isinstance(over.get("npm"), str) else None
    raw_over_api = over.get("api")
    over_api = _clean_base_url(raw_over_api) if raw_over_api else None
    if raw_over_api and over_api is None:
        return None  # Per-model endpoint is a template or non-HTTP URL.
    shape = over.get("shape")
    if shape == "responses":
        proto = "responses"
    elif shape in ("completions", "chat-completions", "chat"):
        proto = "chat-completions"
    elif over_npm:
        if over_npm in _MESSAGES_NPM:
            proto = "messages"
        elif over_npm in _CHAT_NPM:
            proto = "chat-completions"
        elif over_npm in _RESPONSES_NPM:
            proto = "responses"
        else:
            return None  # Model needs an SDK we do not speak.
    else:
        proto = default_protocol
    base = over_api or default_base
    if proto == "messages" and over_api is None and provider_npm not in _MESSAGES_NPM:
        table = _table_route(provider_id, "messages")
        if table:
            base = table[1]
        elif default_protocol != "messages":
            return None
    return proto, base


def parse_models_dev_catalog(
    models_dev: Any,
    provider_id: str,
    default_base_url: Optional[str] = None,
    default_protocol: Optional[str] = None,
) -> Optional[dict[str, dict]]:
    """Turn one models.dev provider into models / pricing / routes."""
    spec = catalog_provider_spec(provider_id, models_dev)
    if spec is None:
        return None
    provider = models_dev[provider_id]
    default_base = (default_base_url or spec["base_url"]).rstrip("/")
    default_proto = default_protocol or spec["protocol"]
    models: dict[str, str] = {}
    pricing: dict[str, dict] = {}
    routes: dict[str, dict] = {}
    raw_models = provider.get("models")
    if isinstance(raw_models, dict):
        for model_id, model in raw_models.items():
            if not isinstance(model, dict):
                continue
            model_type = model.get("type") or "chat"
            if model_type != "chat":
                continue
            resolved = _resolve_model_route(provider_id, provider, model, default_base, default_proto)
            if resolved is None:
                continue
            proto, base = resolved
            mid = str(model_id)
            models[mid] = mid
            entry = _normalise_live_cost(model.get("cost"))
            entry["name"] = str(model.get("name") or mid)
            _apply_limit_metadata(entry, model.get("limit"))
            if model.get("temperature") is False:
                entry["temperature"] = False
            pricing[mid] = entry
            if proto != default_proto or base != default_base:
                routes[mid] = {
                    "protocol": proto,
                    "base_url": base,
                    "endpoint_path": _PROTOCOL_ENDPOINTS[proto],
                }
    return {"models": models, "model_pricing": pricing, "model_routes": routes}


def provider_record_from_catalog(
    provider_id: str,
    models_dev: Any,
    api_key: Optional[str] = None,
) -> ProviderRecord:
    """Build a ready-to-save provider record from a models.dev catalog entry."""
    from .providers import validate_provider_target

    spec = catalog_provider_spec(provider_id, models_dev)
    if spec is None:
        raise ValueError(f"Provider '{provider_id}' is not available in the models.dev catalog")
    parsed = parse_models_dev_catalog(
        models_dev,
        provider_id,
        default_base_url=spec["base_url"],
        default_protocol=spec["protocol"],
    ) or {"models": {}, "model_pricing": {}, "model_routes": {}}
    record = ProviderRecord(
        name=provider_id,
        api_key=api_key or None,
        base_url=spec["base_url"],
        endpoint_path=spec["endpoint_path"],
        models=parsed["models"],
        model_pricing=parsed["model_pricing"],
        model_routes=parsed["model_routes"],
        headers_template=dict(spec["headers_template"]),
        auth_type=spec["auth_type"],
        auth_header_name=spec["auth_header_name"],
        body_template=DEFAULT_BODY_TEMPLATE,
        response_content_path="choices.0.message.content",
        response_usage_input_path="usage.prompt_tokens",
        response_usage_output_path="usage.completion_tokens",
        response_usage_cost_path=None,
    )
    validate_provider_target(record.base_url, record.endpoint_path)
    return record


def _record_protocol(record: ProviderRecord) -> str:
    return endpoint_protocol(record.endpoint_path)


def _keep_known_active_models(record: ProviderRecord) -> None:
    if record.active_models:
        record.active_models = {
            name: flag for name, flag in record.active_models.items()
            if name in record.models
        }


def _build_sync_summary(record: ProviderRecord, label: str, source: str) -> dict:
    priced = sum(
        1 for p in record.model_pricing.values()
        if _num(p.get("input")) > 0 or _num(p.get("output")) > 0
    )
    sample = []
    default_protocol = _record_protocol(record)
    for model_id in list(record.models)[:8]:
        p = record.model_pricing.get(model_id, {})
        sample.append({
            "id": model_id,
            "name": p.get("name", model_id),
            "input": p.get("input", 0.0),
            "output": p.get("output", 0.0),
            "protocol": record.model_routes.get(model_id, {}).get("protocol", default_protocol),
        })
    return {
        "provider": record.name,
        "label": label,
        "models": len(record.models),
        "priced": priced,
        "routes": len(record.model_routes),
        "sample": sample,
        "source": source,
    }


def _apply_catalog_to_record(record: ProviderRecord, parsed: dict, mode: str = "full") -> None:
    """Apply parsed catalog data to ``record``.

    ``mode="existing"`` keeps the user's current model selection (including
    manually added models) and only refreshes pricing/routes for models that
    are still present in the catalog. ``mode="full"`` replaces the selection
    with every catalog model.
    """
    if mode == "existing" and record.models:
        models = dict(record.models)
        pricing = dict(record.model_pricing or {})
        routes = dict(record.model_routes or {})
        updated = 0
        for model_id in list(models):
            if model_id not in parsed["models"]:
                continue
            models[model_id] = parsed["models"][model_id]
            pricing[model_id] = parsed["model_pricing"][model_id]
            route = parsed["model_routes"].get(model_id)
            if route:
                routes[model_id] = route
            else:
                routes.pop(model_id, None)
            updated += 1
        if not updated:
            raise ValueError(
                f"None of the current models for '{record.name}' were found in the catalog"
            )
        record.models = models
        record.model_pricing = pricing
        record.model_routes = routes
    else:
        record.models = parsed["models"]
        record.model_pricing = parsed["model_pricing"]
        record.model_routes = parsed["model_routes"]
    _keep_known_active_models(record)


def _fetch_live_preset_catalog(
    preset: dict[str, Any],
    api_key: str,
    fetcher: Callable[[str, Optional[dict], float], Any],
    timeout: float,
) -> dict:
    auth_headers = {"Authorization": f"Bearer {api_key}"}
    catalog = fetcher(preset["catalog_url"], auth_headers, timeout)
    if preset.get("catalog_format") == "commandcode":
        models_dev = fetcher(MODELS_DEV_URL, None, timeout)
        parsed = parse_commandcode_catalog(catalog, models_dev)
    else:
        parsed = parse_opencode_catalog(catalog, preset["base_url"])
    if not parsed["models"]:
        raise ValueError(
            f"{preset['label']} returned no usable chat models - check the API key / subscription"
        )
    return parsed


def fetch_provider_catalog(
    record: ProviderRecord,
    api_key: Optional[str] = None,
    *,
    fetch_json: Optional[Callable[[str, Optional[dict], float], Any]] = None,
    timeout: float = 30.0,
) -> tuple[dict, str]:
    """Fetch the parsed catalog for a provider without changing ``record``.

    Returns ``(parsed, label)`` where parsed holds ``models``,
    ``model_pricing`` and ``model_routes``.
    """
    fetcher = fetch_json or _http_get_json
    key = record.name
    if key in PRESETS:
        preset = PRESETS[key]
        api_key = api_key or record.api_key
        if not api_key:
            raise ValueError(f"{preset['label']} API key is required to sync models")
        return _fetch_live_preset_catalog(preset, api_key, fetcher, timeout), preset["label"]

    catalog = fetcher(MODELS_DEV_URL, None, timeout)
    spec = catalog_provider_spec(key, catalog)
    if spec is None:
        raise ValueError(f"Provider '{key}' is not available in the models.dev catalog")
    base = (record.base_url or spec["base_url"]).rstrip("/")
    parsed = parse_models_dev_catalog(
        catalog,
        key,
        default_base_url=base,
        default_protocol=_record_protocol(record),
    )
    if not parsed or not parsed["models"]:
        raise ValueError(f"models.dev has no usable chat models for '{key}'")
    return parsed, spec["label"]


def sync_provider_from_catalog(
    record: ProviderRecord,
    models_dev: Any = None,
    *,
    fetch_json: Optional[Callable[[str, Optional[dict], float], Any]] = None,
    timeout: float = 30.0,
    mode: str = "full",
) -> dict:
    """Sync an existing provider from the public models.dev catalog."""
    fetcher = fetch_json or _http_get_json
    catalog = models_dev if models_dev is not None else fetcher(MODELS_DEV_URL, None, timeout)
    spec = catalog_provider_spec(record.name, catalog)
    if spec is None:
        raise ValueError(
            f"Provider '{record.name}' is not available in the models.dev catalog"
        )
    base = (record.base_url or spec["base_url"]).rstrip("/")
    parsed = parse_models_dev_catalog(
        catalog,
        record.name,
        default_base_url=base,
        default_protocol=_record_protocol(record),
    )
    if not parsed or not parsed["models"]:
        raise ValueError(
            f"models.dev has no usable chat models for '{record.name}'"
        )
    _apply_catalog_to_record(record, parsed, mode)
    return _build_sync_summary(record, spec["label"], source="models.dev")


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
    session_header = preset.get("session_header")
    if session_header and not headers.get(session_header):
        headers[session_header] = "ses_" + uuid.uuid4().hex
    record.headers_template = headers
    return preset


def ensure_session_headers(record: ProviderRecord) -> bool:
    """Add required request-session headers to a provider record in place.

    OpenCode Go rejects requests without ``x-opencode-session`` (HTTP 400
    MissingSessionID). Returns True when headers_template changed.
    """
    header = None
    preset = PRESETS.get(record.name)
    if preset:
        header = preset.get("session_header")
    if not header and "opencode.ai/inference/go" in (record.base_url or ""):
        header = "x-opencode-session"
    if not header:
        return False
    headers = dict(record.headers_template or {})
    if headers.get(header):
        return False
    headers[header] = "ses_" + uuid.uuid4().hex
    record.headers_template = headers
    return True


def sync_provider_models(
    record: ProviderRecord,
    api_key: Optional[str] = None,
    *,
    preset_name: Optional[str] = None,
    fetch_json: Optional[Callable[[str, Optional[dict], float], Any]] = None,
    timeout: float = 30.0,
    mode: str = "full",
) -> dict:
    """Fetch models + pricing for a provider and update ``record``.

    Providers with a live preset (OpenCode / OpenCode Go / Command Code) use
    the live API catalog. Every other provider is looked up in the public
    models.dev catalog.

    ``mode="full"`` replaces the model selection with the whole catalog;
    ``mode="existing"`` keeps the current selection and only refreshes
    pricing/routes for models still in the catalog.

    Returns a summary: ``{"provider", "label", "models", "priced", "routes",
    "sample", "source"}``. Raises ValueError for missing keys / unknown
    catalog entries; network errors propagate so the caller can show them.
    """
    if record.on_plan:
        raise ValueError(f"'{record.name}' runs on your subscription; choose its models one by one")
    fetcher = fetch_json or _http_get_json
    key = preset_name or record.name
    if key not in PRESETS:
        if preset_name is not None:
            raise ValueError(f"Provider '{key}' has no auto-sync preset")
        return sync_provider_from_catalog(
            record, fetch_json=fetcher, timeout=timeout, mode=mode
        )
    preset = apply_preset(record, key)
    api_key = api_key or record.api_key
    if not api_key:
        raise ValueError(f"{preset['label']} API key is required to sync models")

    parsed = _fetch_live_preset_catalog(preset, api_key, fetcher, timeout)
    _apply_catalog_to_record(record, parsed, mode)
    return _build_sync_summary(record, preset["label"], source="live")
