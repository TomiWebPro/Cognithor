"""Cognithor CLI service — interactive menus and server CLI.

Submodules:
  cli_service.interactive   — Interactive menu system
  cli_service.server        — Server CLI startup
  cli_service.display       — Rich rendering helpers
  cli_service.prompts       — User input prompts
"""

from importlib import import_module

# Exports from cli_service.interactive are loaded lazily. Importing
# cli_service.interactive eagerly here pulls in cli_service.server before
# `python -m cli_service.server` can execute it, which makes runpy emit a
# RuntimeWarning on every CLI/server launch.
_LAZY_EXPORTS = {
    "interactive_main": ("cli_service.interactive", "interactive_main"),
    "cmd_init": ("cli_service.interactive", "cmd_init"),
    "cmd_status": ("cli_service.interactive", "cmd_status"),
    "cmd_database_menu": ("cli_service.interactive", "cmd_database_menu"),
    "cmd_connection_info": ("cli_service.interactive", "cmd_connection_info"),
    "cmd_agents_menu": ("cli_service.interactive", "cmd_agents_menu"),
    "interactive_detect_db_encryption": ("cli_service.interactive", "detect_db_encryption"),
    "db_exists": ("cli_service.interactive", "db_exists"),
}

__all__ = list(_LAZY_EXPORTS)


def __getattr__(name: str):
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))
