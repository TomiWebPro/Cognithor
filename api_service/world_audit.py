"""One shared cause-line writer for out-of-band world mutations.

Issues #320/#332/#334/#335/#486/#489/#492/#514: the JWT-authenticated REST
surface (and the CLI operator console) mutates agent state directly — notes,
diary, alarms, tab persistence, app installs, time config, agent flags — while
``grep -rn record_action api_service/`` returns zero writes. A human driving
the simulator then sees a changed world with no cause row in
``__past_actions__`` and no replayable command.

Every mutating route below funnels through :func:`record_world_mutation` (or
:func:`record_global_mutation` for clock/registry writes that hit every
agent): one compact, bounded assistant row mirroring the dispatch payload
shapes at ``core/agent/runner.py:260-272``. Never the rendered content, never
full bodies. Best-effort by design — a failed audit write is logged, never a
500 — because the mutation itself already succeeded.

Replayable brace/simulator commands for these transitions are the documented
remainder (each issue asks for both a cause line and a command); this module
closes the observability half through the single shared writer so the three
surfaces cannot drift again.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from fastapi import Request

logger = logging.getLogger(__name__)

_MAX_SUMMARY_CHARS = 300


def get_past_actions_svc(request: Optional[Request]) -> Optional[Any]:
    """The shared audit writer off app.state (None when unmounted)."""
    try:
        return getattr(request.app.state, "past_actions_svc", None) if request else None
    except Exception:
        return None


def get_time_svc(request: Optional[Request]) -> Optional[Any]:
    """The shared clock off app.state (None when unmounted)."""
    try:
        return getattr(request.app.state, "time_svc", None) if request else None
    except Exception:
        return None


def past_actions_svc_dep(request: Request) -> Optional[Any]:
    """FastAPI dependency: the shared audit writer (may be None in tests)."""
    return get_past_actions_svc(request)


def time_svc_dep(request: Request) -> Optional[Any]:
    """FastAPI dependency: the shared clock (may be None in tests)."""
    return get_time_svc(request)


def record_world_mutation(
    past_actions_svc: Optional[Any],
    agent_id: str,
    *,
    app_id: Optional[str],
    action: str,
    summary: str,
    extra: Optional[dict] = None,
    time_svc: Optional[Any] = None,
) -> None:
    """Emit one compact bounded cause row for an out-of-band mutation.

    ``action`` names the transition (``created``/``installed``/``paused`` …);
    ``summary`` is a short human line (bounded); ``extra`` carries bounded
    identifiers only (ids, flags, dates — never content bodies). Never raises.
    """
    if past_actions_svc is None or not agent_id:
        return
    try:
        payload: dict[str, Any] = {"success": True, "action": action}
        if extra:
            for key, value in extra.items():
                if isinstance(value, str) and len(value) > _MAX_SUMMARY_CHARS:
                    value = value[: _MAX_SUMMARY_CHARS - 3] + "..."
                payload[key] = value
        bounded_summary = (summary or "")[:_MAX_SUMMARY_CHARS]
        past_actions_svc.record_action(
            agent_id, "assistant", json.dumps(payload),
            app_id=app_id, summary=bounded_summary, time_svc=time_svc,
        )
    except Exception:
        logger.exception(
            "World-mutation cause line failed for agent %s action %s",
            agent_id, action,
        )


def record_global_mutation(
    past_actions_svc: Optional[Any],
    agent_ids: list[str],
    *,
    app_id: Optional[str],
    action: str,
    summary: str,
    extra: Optional[dict] = None,
    time_svc: Optional[Any] = None,
) -> None:
    """One cause row per affected agent for clock/registry-wide mutations."""
    for agent_id in agent_ids or []:
        record_world_mutation(
            past_actions_svc, agent_id, app_id=app_id, action=action,
            summary=summary, extra=extra, time_svc=time_svc,
        )
