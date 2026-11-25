from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

from core.app.app_manager import AppHandler
from core.past_action.past_actions import past_actions_help_lines

if TYPE_CHECKING:
    from core.past_action.past_actions import PastActionsService

logger = logging.getLogger(__name__)


class PastActionsHandler(AppHandler):
    def __init__(self, past_actions_svc: PastActionsService):
        self._past_actions_svc = past_actions_svc

    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        agent_id = params.get("agent_id", "")
        max_count = params.get("max_past_actions", 15)
        agent_can_change = params.get("agent_can_change_max_past_actions", False)
        interface = self._past_actions_svc.generate_tab_interface(agent_id, max_count, agent_can_change)
        if interface is None:
            label = f" ({tab_label})" if tab_label else ""
            lines = [
                f"[Past Actions]{label}",
                "  Status: Open",
                "",
            ]
            lines.extend(past_actions_help_lines(max_count, agent_can_change))
            lines.append("  (no recent actions)")
            return "\n".join(lines)
        return interface

    def execute(self, params: dict) -> dict:
        return {"success": True, "type": "system_past_actions"}
