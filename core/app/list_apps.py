from __future__ import annotations

from typing import Optional

from apps_service import AppRegistry, AgentAppManager, basics_first, group_apps

from core.app.app_manager import AppHandler

# One compact line per app. The description budget is generous on purpose:
# knowing what an app does is what lets the agent pick the right tool, and the
# context renderer already bounds the tab overall (_CATALOG_MAX_APPS).
_DESC_MAX = 400
# Count bound only: a large install must not make one tab dominant, but the
# default cap covers a normal working set with room to spare.
_CATALOG_MAX_APPS = 48


class ListAppsHandler(AppHandler):
    def __init__(self, app_registry: AppRegistry, agent_app_mgr: AgentAppManager):
        self._app_registry = app_registry
        self._agent_app_mgr = agent_app_mgr

    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        agent_id = params.get("agent_id", "")
        # Issue #462: only app ids are ever read — skip the full config
        # column (SELECT app_id, no record decoding) on this per-turn tab.
        installed = self._agent_app_mgr.list_enabled_agent_app_ids(agent_id) if agent_id else []
        if not installed:
            return ""
        label = f" ({tab_label})" if tab_label else ""
        # Single concise header; keep the command forms parseable/observable.
        lines = [
            f"[Available Apps]{label}",
            "  Multi-command batching: you may execute multiple commands across multiple apps in ONE turn using a valid JSON array (runs sequentially in order to move state forward):",
            '  [{"command": "open", "app_id": "<app_a>"}, {"command": "execute", "app_id": "<app_a>", "action": {"<param>": "<value>"}}, {"command": "execute", "app_id": "<app_b>", "action": {"<param>": "<value>"}}, {"command": "close", "tab_id": "<tab_id>"}]',
            '  Single app call: {"command": "execute", "app_id": "<id>", "action": {"<param>": "<value>"}} (always wrap app calls in "execute", never put an app name or shell command directly in "command").',
        ]
        # NOTE (#462 follow-up, deliberately not done): get_app() is asked for
        # every id — the "+N more" marker counts registry-known apps. The cached
        # registry read is cheap; the removed cost is the per-turn SELECT * +
        # config decode, which the ids query fixes.
        known = {
            app_id: app for app_id in basics_first(installed)
            if (app := self._app_registry.get_app(app_id)) is not None
        }
        shown = 0
        # Basics first: past the bound, an agent must not lose its file, search
        # and terminal apps to the alphabet.
        for group, app_ids in group_apps(known)[:_CATALOG_MAX_APPS]:
            shown += len(app_ids)
            if group is not None:
                # Apps of one kind share an entry; each is still opened and
                # executed under its own id.
                lines.append(f"  {group.name} - {group.description}")
                lines.extend(f"    {app_id}: {group.apps[app_id]}" for app_id in app_ids)
                continue
            app = known[app_ids[0]]
            name = " ".join(str(app.name or "").split())
            desc = " ".join(str(app.description or "").split())
            if len(desc) > _DESC_MAX:
                desc = desc[: _DESC_MAX - 1].rstrip() + "\u2026"
            detail = f" - {name}" if name else ""
            if desc:
                detail += f": {desc}"
            # One line per app; strict valid JSON command stays observable to
            # humans and parseable by the brace parser.
            lines.append(f'  {{"command": "open", "app_id": "{app.app_id}"}}{detail}')
        total = len(known)
        if total > shown:
            lines.append(
                f'  (+{total - shown} more — execute __list_apps__ for the full catalog)'
            )

        return "\n".join(lines)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id", "")
        installed = self._agent_app_mgr.list_enabled_agent_app_ids(agent_id) if agent_id else []
        return {
            "success": True,
            "type": "system_list_apps",
            "app_count": len(installed),
            # Issue #200: the tab shows only a bounded head; the full catalog
            # stays observable on demand via execute (human or agent).
            "apps": basics_first(installed),
        }
