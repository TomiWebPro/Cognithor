"""Programs for models, pictures, voices and more that run on this computer.

Only fixed local addresses are asked, never one a caller names, so this cannot
be used to look around in a network.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

from .models import ProviderRecord
from .providers import DEFAULT_BODY_TEMPLATE, validate_provider_target

_TIMEOUT = 1.2
_MAX_LISTED = 200
_MAX_BYTES = 64 * 1024 * 1024

Fetch = Callable[..., Any]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: D102
        return None


# No proxy and no redirect: whatever is asked stays on this computer.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def local_bytes(url: str, body: Optional[dict] = None, timeout: float = _TIMEOUT) -> bytes:
    """Asks a program on this computer. ``url`` must come from ``SERVICES``."""
    if urllib.parse.urlsplit(url).hostname != "127.0.0.1":
        raise ValueError("Only this computer is asked")
    request = urllib.request.Request(
        url,
        data=None if body is None else json.dumps(body).encode("utf-8"),
        headers={"Accept": "*/*", "Content-Type": "application/json"},
    )
    with _opener.open(request, timeout=timeout) as response:
        data = response.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError("The answer is too large")
    return data


def local_json(url: str, body: Optional[dict] = None, timeout: float = _TIMEOUT) -> Any:
    return json.loads(local_bytes(url, body, timeout))


def _names(data: Any, key: str, field: str, **only: str) -> list[str]:
    return [
        str(item[field]) for item in data[key]
        if isinstance(item, dict) and item.get(field)
        and all(item.get(k) == v for k, v in only.items())
    ]


def _must(condition: Any, names: Optional[list[str]] = None) -> list[str]:
    """Several programs share a port. An answer that does not fit is not theirs."""
    if not condition:
        raise ValueError("Something else answers here")
    return names or []


def _service(label: str, kind: str, port: int, path: str, read: Callable[[Any], list[str]],
             chat: str = "", tasks: tuple[str, ...] = (), body: Optional[dict] = None) -> dict[str, Any]:
    return {
        "label": label, "kind": kind, "at": f"http://127.0.0.1:{port}", "path": path, "read": read,
        "chat": f"http://localhost:{port}{chat}" if chat else None, "tasks": tasks, "body": body,
    }


# ``kind``: what it is for. ``read``: takes the names of its models out of the
# answer, and fails when something else answers. ``chat``: the base URL for
# agents, when its models can answer them. ``tasks``: what the app
# ``local_tools`` can have it do.
SERVICES: dict[str, dict[str, Any]] = {
    # Models to talk to
    "ollama": _service("Ollama", "chat", 11434, "/api/tags",
                       lambda d: _names(d, "models", "name"), chat="/v1"),
    "lmstudio": _service("LM Studio", "chat", 1234, "/v1/models",
                         lambda d: _names(d, "data", "id"), chat="/v1"),
    "jan": _service("Jan", "chat", 1337, "/v1/models",
                    lambda d: _names(d, "data", "id"), chat="/v1"),
    "koboldcpp": _service("KoboldCpp", "chat", 5001, "/v1/models",
                          lambda d: _names(d, "data", "id", owned_by="koboldcpp"), chat="/v1"),
    "llamacpp": _service("llama.cpp", "chat", 8080, "/v1/models",
                         lambda d: _must(_names(d, "data", "id", owned_by="llamacpp"),
                                         _names(d, "data", "id")), chat="/v1"),
    "textgen": _service("Text Generation WebUI", "chat", 5000, "/v1/internal/model/info",
                        lambda d: _must("model_name" in d, [d["model_name"]] if d["model_name"] else []),
                        chat="/v1"),
    "vllm": _service("vLLM", "chat", 8000, "/v1/models",
                     lambda d: _must(_names(d, "data", "id", owned_by="vllm"), _names(d, "data", "id")),
                     chat="/v1"),
    "localai": _service("LocalAI", "chat", 8080, "/system",
                        lambda d: _must("backends" in d and "loaded_models" in d), chat="/v1"),
    "gpt4all": _service("GPT4All", "chat", 4891, "/v1/models",
                        lambda d: _names(d, "data", "id"), chat="/v1"),
    # Pictures and films
    "comfyui": _service("ComfyUI", "image", 8188, "/models/checkpoints",
                        lambda d: _must(isinstance(d, list), [str(m) for m in d]), tasks=("draw",)),
    "sdwebui": _service("Stable Diffusion WebUI", "image", 7860, "/sdapi/v1/sd-models",
                        lambda d: [str(m["title"]) for m in d], tasks=("draw",)),
    "invokeai": _service("InvokeAI", "image", 9090, "/api/v2/models/",
                         lambda d: _names(d, "models", "name", type="main")),
    "swarmui": _service("SwarmUI", "image", 7801, "/API/GetNewSession",
                        lambda d: _must("session_id" in d), body={}),
    "fooocus": _service("Fooocus", "image", 7865, "/config",
                        lambda d: _must("fooocus" in str(d.get("title", "")).lower())),
    # Voices
    "kokoro": _service("Kokoro", "voice", 8880, "/v1/audio/voices",
                       lambda d: [str(v.get("id") or v.get("name")) if isinstance(v, dict) else str(v)
                                  for v in d["voices"]], tasks=("speak",)),
    "speaches": _service("Speaches", "voice", 8000, "/v1/models",
                         lambda d: _must([m for m in d["data"] if m.get("task")],
                                         _names(d, "data", "id", task="text-to-speech")),
                         tasks=("speak",)),
    "alltalk": _service("AllTalk", "voice", 7851, "/api/voices",
                        lambda d: _must(d.get("status") == "success", [str(v) for v in d["voices"]])),
    # Searching, remembering, running and automation
    "searxng": _service("SearXNG", "search", 8888, "/config",
                        lambda d: _must("engines" in d and "categories" in d)),
    "qdrant": _service("Qdrant", "memory", 6333, "/",
                       lambda d: _must("qdrant" in str(d.get("title", "")).lower())),
    "chroma": _service("Chroma", "memory", 8000, "/api/v2/heartbeat",
                       lambda d: _must("nanosecond heartbeat" in d)),
    "jupyter": _service("Jupyter", "code", 8888, "/api", lambda d: _must(set(d) == {"version"})),
    "homeassistant": _service("Home Assistant", "automation", 8123, "/manifest.json",
                              lambda d: _must(d.get("name") == "Home Assistant")),
    "n8n": _service("n8n", "automation", 5678, "/healthz",
                    lambda d: _must(d.get("status") == "ok")),
}


def _ask(service_id: str, fetch: Fetch) -> Optional[dict[str, Any]]:
    service = SERVICES[service_id]
    try:
        models = service["read"](fetch(service["at"] + service["path"], service["body"], _TIMEOUT))
    except Exception:  # Not running, or something else answers at its port.
        return None
    return {
        "id": service_id,
        "label": service["label"],
        "kind": service["kind"],
        "models": models[:_MAX_LISTED],
        "connectable": bool(service["chat"]),
        # Which app reaches it, and for what.
        "app": "local_tools" if service["tasks"] else None,
        "tasks": list(service["tasks"]),
    }


def running_services(fetch: Optional[Fetch] = None) -> list[dict[str, Any]]:
    """The services that answer right now."""
    fetch = fetch or local_json
    with ThreadPoolExecutor(max_workers=len(SERVICES)) as pool:
        return [f for f in pool.map(lambda s: _ask(s, fetch), SERVICES) if f]


def find_local_services(
    providers: list[ProviderRecord], fetch: Optional[Fetch] = None
) -> list[dict[str, Any]]:
    """The services that answer right now, and which provider uses each."""
    found = running_services(fetch)
    for service in found:
        user = provider_of(service["id"], providers)
        service["provider"] = user.name if user else None
        service["added"] = [m for m in service["models"] if user and m in user.models]
    return found


def _address(url: str) -> tuple[str, Optional[int]]:
    parts = urllib.parse.urlsplit(url or "")
    host = (parts.hostname or "").lower()
    try:
        return "localhost" if host in ("127.0.0.1", "::1") else host, parts.port
    except ValueError:
        return host, None


def provider_of(service_id: str, providers: list[ProviderRecord]) -> Optional[ProviderRecord]:
    """The provider that already talks to a local service, whatever its name."""
    chat = SERVICES[service_id]["chat"]
    if not chat:
        return None
    return next((p for p in providers if _address(p.base_url) == _address(chat)), None)


def local_provider(service_id: str, fetch: Optional[Fetch] = None) -> ProviderRecord:
    """A ready-to-save provider for a local service, with all its models."""
    from .model_catalog import change_models, provider_offer

    service = SERVICES.get(service_id)
    if service is None or not service["chat"]:
        raise ValueError(f"'{service_id}' cannot answer agents")
    record = ProviderRecord(
        name=service_id,
        base_url=service["chat"],
        auth_type="none",
        body_template=DEFAULT_BODY_TEMPLATE,
        # A model that is not loaded yet may take a while to answer.
        timeout_seconds=300,
        max_concurrent=1,
    )
    validate_provider_target(record.base_url, record.endpoint_path)
    usable = [m["id"] for m in provider_offer(record, fetch)["models"] if m["usable"]]
    change_models(record, usable, [], fetch)
    return record
