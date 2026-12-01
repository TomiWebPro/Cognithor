"""Shared agent-time helpers for app handlers.

Whole-second ISO-8601 is the cross-app wire format for agent time: it is what
makes write -> persist -> parse -> order agree across ``cron_job``,
``reminder``, ``notify``, ``agent_chat`` and ``agent_mail``.
"""
from __future__ import annotations

import datetime


def iso_seconds(dt: datetime.datetime) -> str:
    """Serialize ``dt`` as whole-second ISO-8601 (the agent-time wire format)."""
    return dt.isoformat(timespec="seconds")
