from __future__ import annotations
import json
import math
import re
import threading
import time
from string import Template
from typing import TYPE_CHECKING, Callable, Optional
from urllib.parse import urlsplit

from log_service import LogService

from . import chatgpt_plan
from .models import Message, ProviderRecord

if TYPE_CHECKING:
    import httpx

DEFAULT_MAX_RESPONSE_BYTES = 5 * 1024 * 1024
DEFAULT_MAX_TOKENS = 32768
MAX_TIMEOUT_SECONDS = 300
MAX_CONTENT_CHARS = 200_000
RETRYABLE_HTTP_STATUSES = frozenset({429, 502, 503, 504})
MAX_RETRY_BACKOFF_SECONDS = 15.0

# Default request body for an OpenAI-compatible chat endpoint. Providers
# created without an explicit template used to store "", which made every
# chat fail with a bare "Expecting value: line 1 column 1" JSON error.
DEFAULT_BODY_TEMPLATE = (
    '{"model": "${model}", "messages": ${messages_json}, '
    '"temperature": ${temperature}, "max_tokens": ${max_tokens}}'
)
# Body of the built-in Anthropic provider.
MESSAGES_BODY_TEMPLATE = (
    '{"model": "${model}", "messages": ${messages_json}, '
    '"temperature": ${temperature}, "max_tokens": ${max_tokens}, '
    '"system": "${system_prompt}"}'
)

# Issue #307: endpoint_path is free-form and commonly carries a credential in
# the query string (e.g. ?api_key=...). httpx echoes the full URL in
# HTTPStatusError, so every message/log line built from a URL must be
# scrubbed — error text travels back to JWT holders through the test routes
# and into the persisted log DB.
_REDACTED = "***redacted***"
_SENSITIVE_QUERY_RE = re.compile(
    r"([?&;](?:api[-_]?key|token|key|secret|password|auth)[^=]*=)([^&\s\"']+)",
    re.IGNORECASE,
)


def redact_url_credentials(url: str) -> str:
    """Replace sensitive query-string values in a URL with a placeholder."""
    if not isinstance(url, str):
        return url
    return _SENSITIVE_QUERY_RE.sub(r"\1" + _REDACTED, url)


def _is_loopback_host(host: str) -> bool:
    h = (host or "").lower().rstrip(".")
    if h in ("localhost",):
        return True
    try:
        import ipaddress as _ip
        return _ip.ip_address(h).is_loopback
    except ValueError:
        return False


def _is_blocked_literal(host: str) -> bool:
    """True when `host` is an IP literal that must never be an LLM target."""
    try:
        import ipaddress as _ip
        ip = _ip.ip_address((host or "").lower().strip("[]"))
    except ValueError:
        return False
    return (
        ip.is_private or ip.is_loopback or ip.is_link_local
        or ip.is_multicast or ip.is_reserved or ip.is_unspecified
    )


def validate_provider_target(base_url: str, endpoint_path: str) -> str:
    """Validate the gateway request target; return the effective URL (#183).

    With httpx an **absolute** `endpoint_path` overrides `base_url` entirely,
    which turned the provider-test route into an SSRF proxy. Enforce:
    absolute paths are rejected unless they are https (or loopback http) and
    target the very same host as `base_url`; IP literals in private /
    loopback / link-local / reserved ranges are refused outright. Raises
    ``ValueError`` with an observable message on violation.
    """
    import urllib.parse as _up
    base = (base_url or "").strip()
    path = (endpoint_path or "").strip()
    if not base:
        raise ValueError("Provider base_url is required")
    b = _up.urlsplit(base)
    if b.scheme not in ("http", "https") or not b.hostname:
        raise ValueError("Provider base_url must be an http(s) URL with a host")
    if b.scheme == "http" and not _is_loopback_host(b.hostname):
        raise ValueError("Provider base_url must use https (http is loopback-only)")
    if _is_blocked_literal(b.hostname):
        raise ValueError(f"Provider base_url targets a blocked address: {b.hostname}")
    if path.startswith("http://") or path.startswith("https://"):
        p = _up.urlsplit(path)
        if p.scheme == "http" and not _is_loopback_host(p.hostname or ""):
            raise ValueError("Absolute endpoint_path must use https (http is loopback-only)")
        if (p.hostname or "").lower() != (b.hostname or "").lower():
            raise ValueError(
                "Absolute endpoint_path must target the configured base_url host"
            )
        if _is_blocked_literal(p.hostname or ""):
            raise ValueError(f"endpoint_path targets a blocked address: {p.hostname}")
        return path
    if not path.startswith("/"):
        path = "/" + path
    return base.rstrip("/") + path


class UsageInfo:
    def __init__(
        self,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost: float = 0.0,
        duration_ms: float = 0.0,
        model: str = "",
        response_bytes: int = 0,
        content_truncated: bool = False,
        original_content_chars: int = 0,
        reasoning_content: str = "",
        # Research 2026-12-18 (E10 gap): prompt-cache accounting. Providers
        # report cache hits/creations in different dialects; keep both split
        # fields so prompt cost can be compared cache-inclusively.
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
    ):
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.cost = cost
        self.duration_ms = duration_ms
        self.model = model
        self.response_bytes = response_bytes
        self.content_truncated = content_truncated
        self.original_content_chars = original_content_chars
        self.reasoning_content = reasoning_content
        self.cache_read_tokens = cache_read_tokens
        self.cache_write_tokens = cache_write_tokens


def _navigate(obj, path: str):
    if not path:
        return None
    parts = path.split(".")
    current = obj
    for part in parts:
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, (list, tuple)):
            try:
                idx = int(part)
                current = current[idx] if 0 <= idx < len(current) else None
            except (ValueError, IndexError):
                return None
        else:
            return None
        if current is None:
            return None
    return current


def _as_count(value) -> int:
    """Coerce a provider-supplied usage count to a sane int (issue #581).

    Usage leaves come from a third-party/admin-configured endpoint and may be
    a non-numeric string (``"N/A"``), a numeric string (``"1.9"``), a float, a
    bool, a container, ``NaN``/``Infinity`` or absent. The old ``int(... or 0)``
    raised ``ValueError``/``TypeError`` on truthy non-numeric values, killing
    an otherwise-successful agent turn purely in accounting. Anything that is
    not a finite non-negative number becomes ``0``; bools are never counted.
    """
    if isinstance(value, bool) or value is None:
        return 0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(number) or number < 0:
        return 0
    return int(number)


def _as_cost(value) -> float:
    """Coerce a provider-supplied usage cost to a sane float (issue #581).

    Same accounting-hardening as :func:`_as_count`, but ``float("nan")`` /
    ``float("inf")`` must not slip through: a non-finite cost would poison
    ``run_loop``'s ``total_cost`` and every usage row that stores it.
    """
    if isinstance(value, bool) or value is None:
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(number) or number < 0:
        return 0.0
    return number


# Research 2026-12-18 (E10 measurement gap): input/output/cost paths are
# configurable per provider, but prompt-cache fields have no provider columns,
# so the common dialects are read by convention under the same usage object as
# the configured input path. A provider speaks one dialect; the first
# *present* leaf wins (a present 0 is a real 0, not a miss).
CACHE_READ_PATHS = (
    "prompt_tokens_details.cached_tokens",  # OpenAI-compatible gateways
    "input_tokens_details.cached_tokens",   # OpenAI Responses
    "cache_read_input_tokens",             # Anthropic
    "prompt_cache_hit_tokens",              # DeepSeek
    "cached_tokens",                       # flat variants
)
CACHE_WRITE_PATHS = (
    "cache_creation_input_tokens",          # Anthropic
    "prompt_tokens_details.cache_creation_tokens",
)


def _cache_paths(record, input_path: Optional[str] = None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Root the well-known cache leaves where the provider's usage lives.

    The usage object is the parent of the configured input/output path
    (``usage.prompt_tokens`` -> ``usage``); an un-dotted path means the
    provider puts usage at the top level. ``input_path`` overrides the record
    for per-model routes, whose protocol fixes where usage lives.
    """
    path = input_path or record.response_usage_input_path or record.response_usage_output_path or ""
    prefix = path.rsplit(".", 1)[0] + "." if "." in path else ""
    return (
        tuple(prefix + p for p in CACHE_READ_PATHS),
        tuple(prefix + p for p in CACHE_WRITE_PATHS),
    )


def _first_count(obj, paths) -> int:
    """Coerce the first present usage leaf among ``paths`` (0 when absent)."""
    for path in paths:
        value = _navigate(obj, path)
        if value is not None:
            return _as_count(value)
    return 0


def _set_nested(obj: dict, path: str, value) -> None:
    """Store ``value`` at a dotted path as nested dicts so ``_navigate`` finds it.

    Streaming usage used to be stored under the literal path string as a flat
    key, which ``_navigate`` (and therefore the caller's token/cost extraction)
    could never resolve. Mirroring the path segments keeps streaming and
    non-streaming ``usage_data`` shapes identical (issue #038).
    """
    parts = path.split(".")
    current = obj
    for part in parts[:-1]:
        nxt = current.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            current[part] = nxt
        current = nxt
    current[parts[-1]] = value


def endpoint_protocol(endpoint_path: Optional[str]) -> str:
    """Name the wire protocol an endpoint path stands for."""
    endpoint = (endpoint_path or "").rstrip("/").lower()
    if endpoint.endswith("/messages"):
        return "messages"
    if endpoint.endswith("/responses"):
        return "responses"
    return "chat-completions"


def _unrouted_protocol(record: ProviderRecord, endpoint_path: Optional[str]) -> str:
    """Wire protocol of a model whose route does not name one.

    The catalog sync stores no route for models that use the provider's own
    endpoint, so that endpoint decides. A provider with its own body template
    or reply path keeps them: they describe the protocol by hand.
    """
    stock_body = (record.body_template or "") in ("", DEFAULT_BODY_TEMPLATE, MESSAGES_BODY_TEMPLATE)
    stock_reply = record.response_content_path in ("choices.0.message.content", "content.0.text")
    return endpoint_protocol(endpoint_path) if stock_body and stock_reply else "chat-completions"


def _wants_cache_marks(base_url: str, protocol: str, model: str) -> bool:
    """Claude reuses a prompt only up to a mark; other models do it unasked."""
    if protocol == "messages":
        return True
    host = (urlsplit(base_url or "").hostname or "").lower()
    return (
        protocol == "chat-completions"
        and (host == "openrouter.ai" or host.endswith(".openrouter.ai"))
        and model.startswith("anthropic/")
    )


def _marked_content(message: Message):
    """The same text in blocks, one per tab, with a mark at two of their ends.

    The last mark covers all that is stable. The one after the first tab keeps
    the system prompt and the app list reusable when a later tab changes. The
    blocks between them matter too: Claude looks back over block ends, so a
    newly opened tab still reuses what was there before it.
    """
    text = message.content
    cuts = sorted({c for c in message.cache_cuts if 0 < c < len(text)})
    if not cuts:
        return text
    blocks = [
        {"type": "text", "text": text[a:b]} for a, b in zip([0] + cuts, cuts + [len(text)])
    ]
    for index in {min(1, len(cuts) - 1), len(cuts) - 1}:
        blocks[index]["cache_control"] = {"type": "ephemeral"}
    return blocks


def _without_marks(body: dict) -> bool:
    """Put split texts back together; True when there were any."""
    found = False
    for message in body.get("messages") or []:
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list) and any("cache_control" in part for part in content):
            message["content"] = "".join(part["text"] for part in content)
            found = True
    return found


def _prepare_messages(
    messages: list[Message], body_template: str
) -> tuple[str, str]:
    has_system = "${system_prompt}" in body_template
    system_prompt = ""
    api_messages = []

    if has_system:
        for m in messages:
            if m.role == "system" and not system_prompt:
                system_prompt = m.content
            else:
                api_messages.append({"role": m.role, "content": m.content})
    else:
        api_messages = [{"role": m.role, "content": m.content} for m in messages]

    messages_json = json.dumps(api_messages, ensure_ascii=False)
    return messages_json, system_prompt


class HttpProvider:
    def __init__(self, record: ProviderRecord, log_service: Optional[LogService] = None):
        self.record = record
        # Gives the token of the user's ChatGPT plan (see chatgpt_plan.py).
        self.plan_token: Optional[Callable[[], str]] = None
        self.log = log_service or LogService()
        # One lazily-created, reusable httpx.Client per provider instance. The
        # client is keyed to its immutable connection settings so a changed
        # provider record transparently gets a fresh client (issue #039).
        self._client = None
        self._client_key = None
        self._client_lock = threading.Lock()
        # Models that answered a request with "temperature" by refusing it.
        self._no_temperature: set[str] = set()
        self._no_cache_marks: set[str] = set()
        # Models that want "max_completion_tokens" in place of "max_tokens".
        self._completion_tokens: set[str] = set()

    def chat(
        self,
        messages: list[Message],
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        on_delta: Optional[Callable[[str, str], None]] = None,
    ) -> tuple[str, UsageInfo]:
        model = model or ""
        if not max_tokens:
            max_tokens = DEFAULT_MAX_TOKENS
        entry = (self.record.model_pricing or {}).get(model)
        if isinstance(entry, dict):
            try:
                model_max_output = int(entry.get("max_output") or 0)
            except (TypeError, ValueError):
                model_max_output = 0
            if model_max_output > 0 and max_tokens > model_max_output:
                max_tokens = model_max_output

        route = (self.record.model_routes or {}).get(model) or {}
        if not isinstance(route, dict):
            route = {}
        route_base = route.get("base_url") or self.record.base_url
        route_endpoint = route.get("endpoint_path") or self.record.endpoint_path
        on_plan = self.record.auth_type == chatgpt_plan.AUTH_TYPE
        if on_plan:
            # The token of the plan goes to OpenAI and nowhere else, whatever
            # the stored record says.
            route, route_base, route_endpoint = {}, chatgpt_plan.API_URL, "/responses"
        protocol = str(
            route.get("protocol") or _unrouted_protocol(self.record, route_endpoint)
        ).lower()
        if protocol not in ("chat-completions", "messages", "responses"):
            protocol = "chat-completions"
        # Claude 4.7 and later, and OpenAI's larger GPT-6 models, answer HTTP
        # 400 to any temperature. The catalog marks those models; see also the
        # 400 handling below.
        refuses_temperature = model in self._no_temperature or (
            isinstance(entry, dict) and entry.get("temperature") is False
        )

        marks = model not in self._no_cache_marks and _wants_cache_marks(
            route_base, protocol, model
        )

        if protocol == "messages":
            # Anthropic Messages wire format (Claude models on OpenCode /
            # Command Code). System prompt is a top-level field.
            api_messages = [
                {"role": m.role, "content": _marked_content(m) if marks else m.content}
                for m in messages if m.role != "system"
            ]
            system_text = "\n\n".join(
                m.content for m in messages if m.role == "system" and m.content
            )
            body = {
                "model": model,
                "messages": api_messages,
                "max_tokens": max_tokens,
            }
            if not refuses_temperature:
                body["temperature"] = temperature
            if system_text:
                body["system"] = system_text
        elif on_plan:
            # The plan takes few fields: no output limit and no temperature,
            # and always a stream.
            body = {
                "model": model,
                "input": [
                    {"role": m.role, "content": m.content}
                    for m in messages if m.role != "system"
                ],
                "store": False,
                "stream": True,
            }
            instructions = "\n\n".join(
                m.content for m in messages if m.role == "system" and m.content
            )
            if instructions:
                body["instructions"] = instructions
        elif protocol == "responses":
            # OpenAI Responses wire format (GPT-5/6 family on OpenCode /
            # Command Code). Keep it simple: one combined input string.
            input_text = "\n\n".join(m.content for m in messages if m.content)
            body = {"model": model, "input": input_text, "store": False}
            if max_tokens:
                # Responses endpoints (e.g. OpenCode Go) reject max_output_tokens < 16.
                body["max_output_tokens"] = max(16, int(max_tokens))
        else:
            messages_json, system_prompt = _prepare_messages(messages, self.record.body_template)

            substitutions = {
                "model": model,
                "messages_json": messages_json,
                "temperature": str(temperature),
                "max_tokens": str(max_tokens),
                "system_prompt": system_prompt,
            }
            body_str = Template(self.record.body_template).substitute(substitutions)

            try:
                body = json.loads(body_str)
            except json.JSONDecodeError as exc:
                self.log.error(
                    f"Failed to parse body template for provider={self.record.name}: {exc}",
                    folder="endpoint/providers", file=__file__,
                )
                raise
            if marks:
                marked = {m.content: _marked_content(m) for m in messages if m.cache_cuts}
                for sent in body.get("messages") or []:
                    text = sent.get("content")
                    if isinstance(text, str) and text in marked:
                        sent["content"] = marked[text]
            if refuses_temperature:
                body.pop("temperature", None)
            if model in self._completion_tokens and "max_tokens" in body:
                body["max_completion_tokens"] = body.pop("max_tokens")

        client = self._get_client()
        max_bytes = DEFAULT_MAX_RESPONSE_BYTES
        # Issue #183: the stored endpoint_path is a free-form string and an
        # absolute URL would override base_url entirely (blind SSRF through
        # the provider-test route). Reject off-host absolute paths and
        # blocked literals before any request is sent. Per-model routes use
        # their own base_url/path and get the same validation.
        try:
            url = validate_provider_target(route_base, route_endpoint)
        except ValueError as exc:
            raise RuntimeError(f"Blocked provider target: {exc}") from exc
        # Issue #227: httpx timeouts are per-operation idle timeouts — a
        # provider that dribbles one line at a time never trips them. Carry
        # one wall-clock deadline for the whole request instead.
        deadline = time.monotonic() + self._resolved_timeout_seconds()

        headers = dict(self.record.headers_template)
        headers["Content-Type"] = "application/json"

        secret = self.record.api_key
        if on_plan:
            if self.plan_token is None:
                raise chatgpt_plan.PlanError("Sign in with ChatGPT first.")
            secret = self.plan_token()
            headers = {
                "Content-Type": "application/json", "Authorization": f"Bearer {secret}",
            }
        elif self.record.auth_type == "bearer":
            headers["Authorization"] = f"Bearer {self.record.api_key}"
        elif self.record.auth_type == "header":
            header_name = self.record.auth_header_name or "x-api-key"
            headers[header_name] = self.record.api_key or ""

        max_retries = max(0, int(self.record.max_retries or 0))
        start = time.perf_counter()
        use_streaming = bool(self.record.is_streaming) and protocol == "chat-completions"
        if (
            # Also when the provider is marked streaming: unless asked to, it
            # answers whole, and the thinking in that answer is never seen.
            on_delta is not None
            and protocol == "chat-completions"
            and (route_endpoint or "").rstrip("/").endswith("/chat/completions")
        ):
            body["stream"] = True
            body.setdefault("stream_options", {"include_usage": True})
            use_streaming = True

        reasoning_content = ""
        try:
            attempt = 0
            while True:
                with client.stream("POST", url, json=body, headers=headers) as resp:
                    # A used-up plan stays used up: asking again helps nobody.
                    worth_another = not (on_plan and resp.status_code == 429)
                    if (
                        resp.status_code in RETRYABLE_HTTP_STATUSES
                        and attempt < max_retries and worth_another
                    ):
                        remaining = deadline - time.monotonic()
                        delay = min(1.0 * (2 ** attempt), MAX_RETRY_BACKOFF_SECONDS)
                        retry_after = resp.headers.get("retry-after")
                        if retry_after:
                            try:
                                delay = min(max(0.0, float(retry_after)), MAX_RETRY_BACKOFF_SECONDS)
                            except ValueError:
                                pass
                        if remaining > 1.0:
                            sleep_for = min(delay, remaining - 1.0)
                            self.log.warning(
                                f"Transient HTTP {resp.status_code} from provider={self.record.name}; "
                                f"retry {attempt + 1}/{max_retries} in {sleep_for:.1f}s",
                                folder="endpoint/providers", file=__file__,
                            )
                            if sleep_for > 0:
                                time.sleep(sleep_for)
                            attempt += 1
                            continue
                    if getattr(resp, "is_error", False):
                        # Surface the provider's error body (e.g. MissingSessionID)
                        # instead of a bare status line, without leaking secrets.
                        import httpx
                        detail = ""
                        try:
                            raw = resp.read()
                            detail = raw[:600].decode("utf-8", errors="replace").strip()
                        except Exception:
                            detail = ""
                        # A model added by hand or synced earlier carries no
                        # catalog mark: ask again the way it wants it.
                        if resp.status_code == 400 and "max_tokens" in body and (
                            "max_completion_tokens" in detail
                        ):
                            body["max_completion_tokens"] = body.pop("max_tokens")
                            self._completion_tokens.add(model)
                            continue
                        if (
                            resp.status_code == 400
                            and "temperature" in body
                            and "temperature" in detail.lower()
                        ):
                            del body["temperature"]
                            self._no_temperature.add(model)
                            continue
                        if (
                            resp.status_code == 400
                            and "cache_control" in detail
                            and _without_marks(body)
                        ):
                            self._no_cache_marks.add(model)
                            continue
                        if detail and secret:
                            detail = detail.replace(secret, _REDACTED)
                        if detail:
                            detail = redact_url_credentials(detail)
                        if on_plan:
                            raise chatgpt_plan.PlanError(
                                chatgpt_plan.explain(resp.status_code, detail)
                            )
                        try:
                            resp.raise_for_status()
                        except httpx.HTTPStatusError as err:
                            if detail:
                                err.args = (f"{err} | {detail}",)
                            raise
                    resp.raise_for_status()
                    elapsed = (time.perf_counter() - start) * 1000
                    if on_plan:
                        events = chatgpt_plan.StreamReader()
                        content, _, response_bytes, reasoning_content = self._parse_streaming_ex(
                            resp, max_bytes, deadline, on_delta=on_delta, translate=events,
                        )
                        usage_data = events.finished
                        if not usage_data:
                            raise chatgpt_plan.PlanError("ChatGPT's answer broke off.")
                    elif use_streaming:
                        content, usage_data, response_bytes, reasoning_content = self._parse_streaming_ex(
                            resp, max_bytes, deadline, on_delta=on_delta,
                        )
                    else:
                        data, response_bytes = self._read_json_body(resp, max_bytes, deadline)
                        if protocol == "messages":
                            content = self._extract_messages_content(data)
                            reasoning_content = self._extract_thinking_content(data)
                            usage_data = data
                        elif protocol == "responses":
                            content = self._extract_responses_content(data)
                            usage_data = data
                        else:
                            content, usage_data = self._parse_json(data)
                            reasoning_content = self._extract_reasoning(data)
                            if on_delta is not None and reasoning_content:
                                on_delta("reasoning", reasoning_content)
                    break
        except Exception as exc:
            self.log.error(
                f"HTTP request failed provider={self.record.name} url={redact_url_credentials(self._request_target(url))}: {redact_url_credentials(str(exc))}",
                folder="endpoint/providers", file=__file__,
            )
            raise

        original_len = len(content)
        content_truncated = False
        if original_len > MAX_CONTENT_CHARS:
            content = content[:MAX_CONTENT_CHARS] + "\n...[truncated]"
            content_truncated = True

        if protocol in ("messages", "responses"):
            input_path, output_path = "usage.input_tokens", "usage.output_tokens"
        else:
            input_path = self.record.response_usage_input_path
            output_path = self.record.response_usage_output_path
        cache_read_paths, cache_write_paths = _cache_paths(self.record, input_path)

        info = UsageInfo(
            # Issue #581: usage leaves are provider-controlled; never let a
            # non-numeric value raise out of accounting and kill the turn.
            input_tokens=_as_count(_navigate(usage_data, input_path)),
            output_tokens=_as_count(_navigate(usage_data, output_path)),
            duration_ms=elapsed,
            model=model,
            response_bytes=response_bytes,
            content_truncated=content_truncated,
            original_content_chars=original_len,
            reasoning_content=reasoning_content,
            # Research 2026-12-18: keep the prompt-cache split when the
            # provider reports it (missing fields stay 0, never an error).
            cache_read_tokens=_first_count(usage_data, cache_read_paths),
            cache_write_tokens=_first_count(usage_data, cache_write_paths),
        )
        if protocol == "messages":
            # Claude counts only what came after the last mark; everyone else
            # counts the whole prompt, and so do the meters and prices here.
            info.input_tokens += info.cache_read_tokens + info.cache_write_tokens
        if self.record.response_usage_cost_path:
            info.cost = _as_cost(_navigate(usage_data, self.record.response_usage_cost_path))
        if info.cost <= 0:
            info.cost = self._estimate_cost(
                model, info.input_tokens, info.output_tokens,
                info.cache_read_tokens, info.cache_write_tokens,
            )

        return content, info

    def _estimate_cost(
        self, model: str, input_tokens: int, output_tokens: int,
        cache_read: int = 0, cache_write: int = 0,
    ) -> float:
        """Compute USD cost from synced per-1M-token prices when provider omits it.

        ``input_tokens`` is the whole prompt. Its reused and newly stored parts
        have prices of their own; without those they cost what the rest costs.
        """
        entry = (self.record.model_pricing or {}).get(model)
        if not isinstance(entry, dict):
            return 0.0
        input_price = _as_cost(entry.get("input"))
        output_price = _as_cost(entry.get("output"))
        if input_price <= 0 and output_price <= 0:
            return 0.0
        cache_read = min(max(0, cache_read), max(0, input_tokens))
        cache_write = min(max(0, cache_write), max(0, input_tokens) - cache_read)
        return (
            (max(0, input_tokens) - cache_read - cache_write) * input_price
            + cache_read * (_as_cost(entry.get("cache_read")) or input_price)
            + cache_write * (_as_cost(entry.get("cache_write")) or input_price)
            + max(0, output_tokens) * output_price
        ) / 1_000_000.0

    @staticmethod
    def _extract_messages_content(data: dict) -> str:
        if not isinstance(data, dict):
            return ""
        blocks = data.get("content")
        if isinstance(blocks, str):
            return blocks
        parts: list[str] = []
        if isinstance(blocks, list):
            for block in blocks:
                if isinstance(block, dict):
                    text = block.get("text")
                    if isinstance(text, str) and block.get("type") in (None, "text", "output_text"):
                        parts.append(text)
        return "".join(parts)

    @staticmethod
    def _extract_thinking_content(data: dict) -> str:
        if not isinstance(data, dict):
            return ""
        blocks = data.get("content")
        parts: list[str] = []
        if isinstance(blocks, list):
            for block in blocks:
                if isinstance(block, dict) and block.get("type") in ("thinking", "reasoning"):
                    text = block.get("thinking") or block.get("text")
                    if isinstance(text, str):
                        parts.append(text)
        return "".join(parts)

    @staticmethod
    def _extract_responses_content(data: dict) -> str:
        if not isinstance(data, dict):
            return ""
        output_text = data.get("output_text")
        if isinstance(output_text, str) and output_text:
            return output_text
        parts: list[str] = []
        output = data.get("output")
        if isinstance(output, list):
            for item in output:
                if not isinstance(item, dict):
                    continue
                content = item.get("content")
                if isinstance(content, str):
                    parts.append(content)
                elif isinstance(content, list):
                    for block in content:
                        if isinstance(block, dict):
                            text = block.get("text")
                            if isinstance(text, str) and block.get("type") in (None, "output_text", "text"):
                                parts.append(text)
                elif isinstance(item.get("text"), str):
                    parts.append(item["text"])
        if not parts:
            # Some compatible gateways flatten to the chat-completions shape.
            try:
                return str(data["choices"][0]["message"]["content"] or "")
            except (KeyError, IndexError, TypeError):
                return ""
        return "".join(parts)

    def _resolved_timeout_seconds(self) -> int:
        try:
            ts = int(self.record.timeout_seconds or 60)
        except Exception:
            ts = 60
        return max(1, min(ts, MAX_TIMEOUT_SECONDS))

    def _connection_key(self):
        # Only connection-level settings belong here: base_url and the clamped
        # timeout. Auth/headers/body are applied per request in chat(), so a
        # change to those needs no client rebuild.
        return (self.record.base_url, self._resolved_timeout_seconds())

    def _build_client(self):
        import httpx
        ts = self._resolved_timeout_seconds()
        timeout = httpx.Timeout(connect=min(10.0, float(ts)), read=float(ts), write=float(ts), pool=float(ts))
        return httpx.Client(base_url=self.record.base_url, timeout=timeout)

    def _get_client(self):
        """Return the shared client, rebuilding only if connection settings changed."""
        key = self._connection_key()
        with self._client_lock:
            if self._client is not None and self._client_key == key:
                return self._client
            old = self._client
            self._client = self._build_client()
            self._client_key = key
        if old is not None:
            self._close_client(old)
        return self._client

    @staticmethod
    def _close_client(client) -> None:
        try:
            client.close()
        except Exception:
            pass

    def close(self) -> None:
        """Release the pooled client. Safe to call more than once."""
        with self._client_lock:
            client = self._client
            self._client = None
            self._client_key = None
        if client is not None:
            self._close_client(client)

    def _request_target(self, path: str) -> str:
        base = (self.record.base_url or "").rstrip("/")
        p = path or ""
        if p.startswith("http://") or p.startswith("https://"):
            return p
        if not p.startswith("/"):
            p = "/" + p
        return f"{base}{p}" if base else p

    def _read_bounded_bytes(self, resp, max_bytes: int, deadline: float | None = None) -> tuple[bytes, int]:
        chunks = bytearray()
        total = 0
        for chunk in resp.iter_bytes():
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                raise RuntimeError(
                    f"Response too large for provider={self.record.name} url={redact_url_credentials(self._request_target(self.record.endpoint_path))} "
                    f"bytes_read>{max_bytes} limit={max_bytes}"
                )
            # Issue #227: bound wall-clock time, not just bytes — a trickling
            # provider must fail at the deadline instead of hanging the turn.
            if deadline is not None and time.monotonic() >= deadline:
                raise RuntimeError(
                    f"Response timed out for provider={self.record.name} url={self._request_target(self.record.endpoint_path)} "
                    f"bytes_read={total} limit={max_bytes}"
                )
            chunks.extend(chunk)
        return bytes(chunks), total

    def _read_json_body(self, resp, max_bytes: int, deadline: float | None = None) -> tuple[dict, int]:
        raw, total = self._read_bounded_bytes(resp, max_bytes, deadline)
        try:
            text = raw.decode(resp.encoding or "utf-8", errors="replace")
            return json.loads(text), total
        except Exception as exc:
            raise RuntimeError(
                f"Failed to parse JSON response provider={self.record.name} url={redact_url_credentials(self._request_target(self.record.endpoint_path))} "
                f"bytes_read={total} limit={max_bytes}: {exc}"
            ) from exc

    def _parse_json(self, data: dict) -> tuple[str, dict]:
        content = _navigate(data, self.record.response_content_path) or ""
        usage_data = data
        if self.record.response_usage_input_path or self.record.response_usage_output_path:
            usage_path = self.record.response_usage_input_path or self.record.response_usage_output_path
            top_key = usage_path.split(".")[0] if usage_path else None
            if top_key and top_key in data:
                usage_data = data
        return str(content), usage_data

    @staticmethod
    def _extract_reasoning(obj: dict) -> str:
        for path in (
            "choices.0.message.reasoning_content",
            "choices.0.message.reasoning",
            "message.thinking",
        ):
            val = _navigate(obj, path)
            if isinstance(val, str) and val:
                return val
        return ""

    @staticmethod
    def _extract_reasoning_delta(chunk: dict) -> str:
        for path in (
            "choices.0.delta.reasoning_content",
            "choices.0.delta.reasoning",
            "message.thinking",
        ):
            val = _navigate(chunk, path)
            if isinstance(val, str) and val:
                return val
        return ""

    def _parse_streaming(self, resp, max_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
                           deadline: float | None = None) -> tuple[str, dict, int]:
        content, usage_data, total, _ = self._parse_streaming_ex(resp, max_bytes, deadline)
        return content, usage_data, total

    def _parse_streaming_ex(
        self,
        resp,
        max_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
        deadline: float | None = None,
        on_delta: Optional[Callable[[str, str], None]] = None,
        translate: Optional[Callable[[dict], dict]] = None,
    ) -> tuple[str, dict, int, str]:
        content_parts = []
        reasoning_parts = []
        usage_data: dict = {}
        total = 0
        # All configured usage paths are harvested from every chunk (including a
        # dedicated final usage-only chunk) and stored at their nested path so
        # the caller's _navigate(usage_data, path) lookups resolve (issue #038).
        cache_read_paths, cache_write_paths = _cache_paths(self.record)
        usage_paths = [
            p for p in (
                self.record.response_usage_input_path,
                self.record.response_usage_output_path,
                self.record.response_usage_cost_path,
            ) if p
        ] + list(cache_read_paths) + list(cache_write_paths)
        stream_content_path = self.record.response_content_path or ""
        delta_content_path = (
            stream_content_path.replace(".message.", ".delta.")
            if ".message." in stream_content_path
            else stream_content_path
        )

        def _process(raw_line: bytes | str | None) -> None:
            if raw_line is None:
                return
            if isinstance(raw_line, bytes):
                line = raw_line.decode(resp.encoding or "utf-8", errors="replace")
            else:
                line = raw_line
            if not line.strip():
                return
            # tolerate SSE-style "data: {...}" lines
            s = line.strip()
            if s.startswith("data:"):
                s = s[5:].strip()
            if s == "[DONE]":
                return
            try:
                chunk = json.loads(s)
            except json.JSONDecodeError:
                return
            if translate is not None:
                chunk = translate(chunk)
            reasoning_part = self._extract_reasoning_delta(chunk)
            if reasoning_part:
                reasoning_parts.append(reasoning_part)
                if on_delta is not None:
                    try:
                        on_delta("reasoning", reasoning_part)
                    except Exception:
                        pass
            content_part = _navigate(chunk, delta_content_path)
            if content_part is None and delta_content_path != stream_content_path:
                content_part = _navigate(chunk, stream_content_path)
            if content_part:
                text = str(content_part)
                content_parts.append(text)
                if on_delta is not None:
                    try:
                        on_delta("content", text)
                    except Exception:
                        pass
            for path in usage_paths:
                val = _navigate(chunk, path)
                if val is not None:
                    _set_nested(usage_data, path, val)

        # Issue #216: count the RAW byte stream, not yielded lines. httpx's
        # LineDecoder buffers an unterminated line without yielding, so a cap
        # checked only on iter_lines() output grows without bound on a single
        # newline-free body. Issue #227: check the wall-clock deadline on
        # every chunk so a trickling stream fails instead of hanging the turn.
        buf = bytearray()
        for raw_chunk in resp.iter_bytes():
            if not raw_chunk:
                continue
            total += len(raw_chunk)
            if total > max_bytes:
                raise RuntimeError(
                    f"Response too large for provider={self.record.name} url={redact_url_credentials(self._request_target(self.record.endpoint_path))} "
                    f"bytes_read>{max_bytes} limit={max_bytes}"
                )
            if deadline is not None and time.monotonic() >= deadline:
                raise RuntimeError(
                    f"Response timed out for provider={self.record.name} url={redact_url_credentials(self._request_target(self.record.endpoint_path))} "
                    f"bytes_read={total} limit={max_bytes}"
                )
            buf.extend(raw_chunk)
            while True:
                nl = buf.find(b"\n")
                if nl < 0:
                    break
                _process(bytes(buf[:nl + 1]))
                del buf[:nl + 1]
        if buf:
            _process(bytes(buf))
        return "".join(content_parts), usage_data, total, "".join(reasoning_parts)
