from __future__ import annotations
from dataclasses import dataclass
from typing import Optional


def parse_model_ref(model_ref: str) -> tuple[str, str]:
    provider, _, model = model_ref.partition("::")
    return provider, model


def build_model_ref(provider: str, model: str) -> str:
    return f"{provider}::{model}"


@dataclass
class AgentRecord:
    id: Optional[int] = None
    agent_id: str = ""
    name: str = ""
    owner: Optional[str] = None
    context_window: int = 1_000_000
    model_ref: Optional[str] = None
    backup_model_ref: Optional[str] = None
    max_past_actions: int = 200
    agent_can_change_max_past_actions: bool = False
    show_context_window: bool = True
    show_notes: bool = True
    show_diary: bool = True
    show_time: bool = True
    status: str = "active"
    last_context: Optional[str] = None
    last_context_updated_at: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
