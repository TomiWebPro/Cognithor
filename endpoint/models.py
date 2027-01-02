from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Message:
    role: str
    content: str
    # Offsets in ``content`` where a part that stays the same between requests
    # ends. Claude only reuses a prompt up to a place that is marked for it.
    cache_cuts: tuple[int, ...] = ()


@dataclass
class ProviderRecord:
    id: Optional[int] = None
    name: str = ""
    api_key: Optional[str] = None
    base_url: str = ""
    endpoint_path: str = "/chat/completions"
    models: dict[str, str] = field(default_factory=dict)
    active_models: dict[str, bool] = field(default_factory=dict)
    # Per-model pricing in USD per 1M tokens:
    #   {"model-id": {"input": 0.15, "output": 0.6, "cache_read": ..., "cache_write": ...,
    #                 "context": 200000, "name": "Display Name"}}
    model_pricing: dict[str, dict] = field(default_factory=dict)
    # Per-model protocol overrides for catalogs that mix wire protocols:
    #   {"model-id": {"protocol": "messages", "base_url": "...", "endpoint_path": "/messages"}}
    model_routes: dict[str, dict] = field(default_factory=dict)
    headers_template: dict[str, str] = field(default_factory=dict)
    auth_type: str = "bearer"
    auth_header_name: Optional[str] = None
    body_template: str = ""
    response_content_path: str = "choices.0.message.content"
    response_usage_input_path: str = "usage.prompt_tokens"
    response_usage_output_path: str = "usage.completion_tokens"
    response_usage_cost_path: Optional[str] = None
    is_streaming: Optional[bool] = None
    is_active: Optional[bool] = None
    max_retries: int = 3
    timeout_seconds: int = 60
    max_concurrent: int = 5

    @property
    def on_plan(self) -> bool:
        """Answers come from the user's subscription, so there is no key."""
        return self.auth_type in ("chatgpt_plan", "claude_code")


@dataclass
class EndpointStatus:
    provider: str
    available: bool = False
    latency_ms: Optional[float] = None
    last_checked: Optional[str] = None
    error: Optional[str] = None


@dataclass
class UsageRecord:
    id: Optional[int] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost: float = 0.0
    duration_ms: Optional[float] = None
    status: str = "completed"
    timestamp: Optional[str] = None
    context: Optional[str] = None
