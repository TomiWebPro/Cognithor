from __future__ import annotations
import json
import math
import threading
import time
from string import Template
from typing import TYPE_CHECKING, Optional

from log_service import LogService

from .models import Message, ProviderRecord

if TYPE_CHECKING:
    import httpx

DEFAULT_MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_TIMEOUT_SECONDS = 120
MAX_CONTENT_CHARS = 200_000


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
    ):
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.cost = cost
        self.duration_ms = duration_ms
        self.model = model
        self.response_bytes = response_bytes
        self.content_truncated = content_truncated
        self.original_content_chars = original_content_chars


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
        self.log = log_service or LogService()
        # One lazily-created, reusable httpx.Client per provider instance. The
        # client is keyed to its immutable connection settings so a changed
        # provider record transparently gets a fresh client (issue #039).
        self._client = None
        self._client_key = None
        self._client_lock = threading.Lock()

    def chat(
        self,
        messages: list[Message],
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> tuple[str, UsageInfo]:
        model = model or ""
        if not max_tokens:
            max_tokens = 4096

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

        client = self._get_client()
        url = self.record.endpoint_path
        max_bytes = DEFAULT_MAX_RESPONSE_BYTES

        headers = dict(self.record.headers_template)
        headers["Content-Type"] = "application/json"

        if self.record.auth_type == "bearer":
            headers["Authorization"] = f"Bearer {self.record.api_key}"
        elif self.record.auth_type == "header":
            header_name = self.record.auth_header_name or "x-api-key"
            headers[header_name] = self.record.api_key or ""

        start = time.perf_counter()
        try:
            with client.stream("POST", url, json=body, headers=headers) as resp:
                resp.raise_for_status()
                elapsed = (time.perf_counter() - start) * 1000
                if self.record.is_streaming:
                    content, usage_data, response_bytes = self._parse_streaming(resp, max_bytes)
                else:
                    data, response_bytes = self._read_json_body(resp, max_bytes)
                    content, usage_data = self._parse_json(data)
        except Exception as exc:
            self.log.error(
                f"HTTP request failed provider={self.record.name} url={self._request_target(url)}: {exc}",
                folder="endpoint/providers", file=__file__,
            )
            raise

        original_len = len(content)
        content_truncated = False
        if original_len > MAX_CONTENT_CHARS:
            content = content[:MAX_CONTENT_CHARS] + "\n...[truncated]"
            content_truncated = True

        info = UsageInfo(
            # Issue #581: usage leaves are provider-controlled; never let a
            # non-numeric value raise out of accounting and kill the turn.
            input_tokens=_as_count(_navigate(usage_data, self.record.response_usage_input_path)),
            output_tokens=_as_count(_navigate(usage_data, self.record.response_usage_output_path)),
            duration_ms=elapsed,
            model=model,
            response_bytes=response_bytes,
            content_truncated=content_truncated,
            original_content_chars=original_len,
        )
        if self.record.response_usage_cost_path:
            info.cost = _as_cost(_navigate(usage_data, self.record.response_usage_cost_path))

        return content, info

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

    def _read_bounded_bytes(self, resp, max_bytes: int) -> tuple[bytes, int]:
        chunks = bytearray()
        total = 0
        for chunk in resp.iter_bytes():
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                raise RuntimeError(
                    f"Response too large for provider={self.record.name} url={self._request_target(self.record.endpoint_path)} "
                    f"bytes_read>{max_bytes} limit={max_bytes}"
                )
            chunks.extend(chunk)
        return bytes(chunks), total

    def _read_json_body(self, resp, max_bytes: int) -> tuple[dict, int]:
        raw, total = self._read_bounded_bytes(resp, max_bytes)
        try:
            text = raw.decode(resp.encoding or "utf-8", errors="replace")
            return json.loads(text), total
        except Exception as exc:
            raise RuntimeError(
                f"Failed to parse JSON response provider={self.record.name} url={self._request_target(self.record.endpoint_path)} "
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

    def _parse_streaming(self, resp, max_bytes: int = DEFAULT_MAX_RESPONSE_BYTES) -> tuple[str, dict, int]:
        content_parts = []
        usage_data: dict = {}
        total = 0
        # All configured usage paths are harvested from every chunk (including a
        # dedicated final usage-only chunk) and stored at their nested path so
        # the caller's _navigate(usage_data, path) lookups resolve (issue #038).
        usage_paths = [
            p for p in (
                self.record.response_usage_input_path,
                self.record.response_usage_output_path,
                self.record.response_usage_cost_path,
            ) if p
        ]
        for raw_line in resp.iter_lines():
            if raw_line is None:
                continue
            if isinstance(raw_line, bytes):
                line_bytes = raw_line
                line = raw_line.decode(resp.encoding or "utf-8", errors="replace")
            else:
                line = raw_line
                line_bytes = line.encode(resp.encoding or "utf-8", errors="replace")
            total += len(line_bytes) + 1
            if total > max_bytes:
                raise RuntimeError(
                    f"Response too large for provider={self.record.name} url={self._request_target(self.record.endpoint_path)} "
                    f"bytes_read>{max_bytes} limit={max_bytes}"
                )
            if not line.strip():
                continue
            # tolerate SSE-style "data: {...}" lines
            s = line.strip()
            if s.startswith("data:"):
                s = s[5:].strip()
            if s == "[DONE]":
                continue
            try:
                chunk = json.loads(s)
            except json.JSONDecodeError:
                continue
            content_part = _navigate(chunk, self.record.response_content_path)
            if content_part:
                content_parts.append(str(content_part))
            for path in usage_paths:
                val = _navigate(chunk, path)
                if val is not None:
                    _set_nested(usage_data, path, val)
        return "".join(content_parts), usage_data, total
