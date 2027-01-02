from __future__ import annotations

from .models import AppRecord, AgentAppRecord, AppManifest, AppParameter
from .database import AppRegistry, AgentAppManager, generate_app_id, validate_icon
from .groups import APP_GROUPS, AppGroup, group_apps
from .sets import APP_SETS, AppSet, basics_first, get_app_set, install_app_set

__all__ = [
    "AppRecord",
    "AgentAppRecord",
    "AppManifest",
    "AppParameter",
    "AppRegistry",
    "AgentAppManager",
    "generate_app_id",
    "validate_icon",
    "APP_GROUPS",
    "AppGroup",
    "group_apps",
    "APP_SETS",
    "AppSet",
    "basics_first",
    "get_app_set",
    "install_app_set",
]
