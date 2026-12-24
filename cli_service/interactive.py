"""Interactive CLI menu — refactored from api_service/cli_launcher.py.

Uses rich for colorful rendering, panels, tables, and spinners.
Breadcrumb navigation, step guidance, and context-sensitive hints.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

from rich.cells import cell_len
from rich.text import Text
from rich.panel import Panel
from rich.live import Live
from rich import box as rich_box

from cli_service.display import (
    console,
    print_banner,
    print_header,
    print_section,
    print_step,
    print_success,
    print_error,
    print_warning,
    print_info,
    print_dim,
    print_hint,
    print_table,
    print_credentials_box,
    print_passkey_box,
    print_status_panel,
    print_encryption_status_panel,
    spinner,
    print_empty,
)
from cli_service.prompts import ask, ask_secret, confirm, choose, pause
from cli_service.server import detect_db_encryption
from cli_service.onboarding import cmd_init

def db_exists() -> bool:
    return DB_PATH.exists()


PYSQLCIPHER_AVAILABLE = False
try:
    from pysqlcipher3 import dbapi2 as _pysqlcipher
    PYSQLCIPHER_AVAILABLE = True
except ImportError:
    pass

DATA_DIR = Path(os.environ.get("COGNITHOR_DATA_DIR")
                 or Path(__file__).resolve().parent.parent / "data").expanduser().resolve()
DB_PATH = DATA_DIR / "cognithor.db"
APPS_DIR = Path(__file__).resolve().parent.parent / "apps"

# First-agent defaults for the operator console. The historical API defaults
# (4096 ctx / 15 past actions) are flagged by this very console as "too small
# for complex tasks" / "extremely limited", so the human onboarding path starts
# from research-backed values instead: a 1M context cap and a 128-row window.
# The REST API's own defaults are unchanged.
CREATE_AGENT_DEFAULT_CONTEXT_WINDOW = 1_000_000
CREATE_AGENT_DEFAULT_MAX_PAST_ACTIONS = 128

CONFIG: dict = {
    "config_mgr": None,
    "tracker": None,
    "agent_mgr": None,
    "app_registry": None,
    "agent_app_mgr": None,
    "use_encryption": False,
}


def _init_services(use_encryption: bool = False) -> None:
    if CONFIG["config_mgr"] is not None:
        return

    CONFIG["use_encryption"] = use_encryption

    from log_service import LogDatabase, LogService
    from endpoint.database import Tracker
    from api_service.database import ApiConfigManager
    from agents_service.database import AgentManager
    from apps_service.database import AppRegistry, AgentAppManager
    from core import TimeService
    from secure_db_service import SecureDbService

    log_db = LogDatabase(
        db_path=DATA_DIR / "cognithor_logs.db",
        use_encryption=use_encryption,
    )
    log_svc = LogService(database=log_db)
    CONFIG["log_service"] = log_svc

    svc = SecureDbService(
        db_path=DB_PATH,
        use_encryption=use_encryption,
        wal_mode=True,
        retry_attempts=5,
        retry_delay_seconds=0.1,
        service_name="Cognithor",
        key_name="db_key",
    )

    CONFIG["tracker"] = Tracker(
        db_path=DB_PATH,
        svc=svc,
        log_service=log_svc,
    )

    CONFIG["config_mgr"] = ApiConfigManager(
        db_path=DB_PATH,
        svc=svc,
        key_name="db_key",
    )

    CONFIG["agent_mgr"] = AgentManager(svc=svc)

    app_registry = AppRegistry(svc=svc)
    app_registry.scan_apps_directory(str(APPS_DIR))
    CONFIG["app_registry"] = app_registry
    CONFIG["agent_app_mgr"] = AgentAppManager(svc=svc)

    from core import AppTabManager, TimeService, DiaryService, AlarmService, AlarmScheduler, PastActionsService

    app_tab_mgr = AppTabManager(svc=svc, app_registry=app_registry, agent_app_mgr=CONFIG["agent_app_mgr"])
    app_tab_mgr.scan_app_handlers(str(APPS_DIR))
    CONFIG["app_tab_mgr"] = app_tab_mgr
    CONFIG["time_svc"] = TimeService(svc=svc)
    CONFIG["diary_svc"] = DiaryService(svc=svc)
    CONFIG["past_actions_svc"] = PastActionsService(svc=svc)
    CONFIG["alarm_svc"] = AlarmService(svc=svc, time_svc=CONFIG["time_svc"])
    alarm_scheduler = AlarmScheduler(
        svc=svc,
        time_svc=CONFIG["time_svc"],
        agent_mgr=CONFIG["agent_mgr"],
        past_actions_svc=CONFIG.get("past_actions_svc"),
    )
    alarm_scheduler.start()
    CONFIG["alarm_scheduler"] = alarm_scheduler

    print_empty()
    print_step(3, 3, "Initialization complete")
    enc_label = "encrypted" if use_encryption else "plain-text"
    print_success(f"Database initialized ({enc_label})")
    print_hint("Next: Set up providers with API keys in 'Provider management'")


def _cli_record(agent_id: str, app_id, action: str, summary: str, extra=None) -> None:
    """One compact cause row for an operator-console world mutation (#497).

    Mirrors the REST shared writer (api_service/world_audit.py): same compact
    shape, bounded summary, never content bodies, never raises.
    """
    try:
        import json as _json

        past = CONFIG.get("past_actions_svc")
        time_svc = CONFIG.get("time_svc")
        if past is None or not agent_id:
            return
        payload = {"success": True, "action": action}
        if extra:
            for key, value in extra.items():
                if isinstance(value, str) and len(value) > 300:
                    value = value[:297] + "..."
                payload[key] = value
        past.record_action(
            agent_id, "assistant", _json.dumps(payload),
            app_id=app_id, summary=(summary or "")[:300], time_svc=time_svc,
        )
    except Exception:
        logger.exception(
            "CLI cause line failed for agent %s action %s", agent_id, action)


def cmd_status() -> None:
    config_mgr = CONFIG["config_mgr"]
    tracker = CONFIG["tracker"]

    config = config_mgr.get_all_config()
    providers = tracker.list_providers()
    active = [p.name for p in providers if any(p.active_models.values()) or p.is_active]

    print_empty()
    print_status_panel([
        ("Database", str(DB_PATH)),
        ("Encryption", "ENCRYPTED" if CONFIG["use_encryption"] else "plain-text"),
        ("API Host", f"{config.get('api_host', '0.0.0.0')}:{config.get('api_port', '4464')}"),
        ("Providers", str(len(providers))),
        ("Active", active[0] if active else "(none)"),
    ])

    if providers:
        rows = []
        for p in providers:
            status = "●" if (any(p.active_models.values()) or p.is_active) else "○"
            key = "✓ SET" if p.api_key else "✗ NOT SET"
            active_m = ', '.join(m for m, ok in p.active_models.items() if ok) if p.active_models else ''
            models_info = active_m if active_m else (', '.join(p.models) if p.models else '-')
            rows.append([status, p.name, models_info, key])
        status_w = max(cell_len(r[0]) for r in rows)
        print_table(
            ["", "Provider", "Active Models", "API Key"],
            rows,
            title="Providers",
            col_widths=[status_w],
            justify=["center"],
        )

    print_empty()
    print_info("Auth: POST /token with username + password to receive JWT")


def _pick_provider(tracker, title: str = "Select provider") -> tuple:
    providers = tracker.list_providers()
    if not providers:
        print_warning("No providers configured")
        pause()
        return None, None
    names = [p.name for p in providers]
    idx = choose(names, title=title)
    return providers[idx], names[idx]


def _pick_model_ref(tracker, prompt_title: str = "Select model") -> Optional[str]:
    from agents_service import build_model_ref

    while True:
        providers = tracker.list_providers()
        if not providers:
            print_warning("No providers configured")
            # No provider at all: the guided setup would dead-end here and the
            # new agent would stay model-less. Offer the same creation flow the
            # Provider menu uses, inline.
            if not confirm("Create a provider now?", default=True):
                pause()
                return None
            _create_provider_guided(tracker)
            providers = tracker.list_providers()
            if not providers:
                pause()
                return None
        # A provider that already has a key can actually run the model it
        # serves; list those first so the default choice is a usable one (a
        # fresh install otherwise defaults to a catalog provider with no key -
        # Q20/Q25 friction).
        ordered = sorted(providers, key=lambda p: 0 if getattr(p, "api_key", None) else 1)
        pnames = [p.name for p in ordered] + ["+ Add a new provider"]
        pidx = choose(pnames, title=f"{prompt_title} — Provider")
        if pidx == len(ordered):
            # the newcomer's provider is not in the list yet - create it here
            # instead of sending them back to the main menu
            _create_provider_guided(tracker)
            continue
        provider = ordered[pidx]
        if not provider.models:
            print_warning(f"No models for {provider.name}")
            pause()
            return None
        mlist = list(provider.models.keys())
        midx = choose(mlist, title=f"{prompt_title} — Model for {provider.name}")
        return build_model_ref(provider.name, mlist[midx])


def _ensure_provider_key(provider_name: str, tracker) -> bool:
    """Offer to set the provider API key when it is missing.

    A model link without a key cannot run a goal, so the follow-up asks for
    the key right here instead of sending the newcomer into the provider menu.
    Returns True when a key was set.
    """
    providers = tracker.list_providers() if tracker is not None else []
    provider = next((p for p in providers if p.name == provider_name), None)
    if provider is None or provider.api_key:
        return False
    if not confirm(f"Provider '{provider_name}' has no API key. Set it now?",
                   default=True):
        return False
    key = ask_secret("API Key",
                    hint=f"Stored in the database for provider {provider_name}")
    if not key:
        print_warning("Cancelled")
        return False
    provider.api_key = key
    tracker.save_provider(provider)
    print_success(f"API key set for {provider_name}")
    return True


def _link_primary_model(agent, agent_mgr, tracker) -> Optional[str]:
    """Pick a provider model and link it as the agent's primary model."""
    ref = _pick_model_ref(tracker, "Primary model")
    if ref is None:
        return None
    agent_mgr.update_agent(agent.agent_id, model_ref=ref)
    _cli_record(agent.agent_id, None, "flags_set",
                "Agent primary model changed via operator console",
                extra={"type": "agent", "fields": ["model_ref"]})
    print_success(f"Linked {agent.agent_id} primary → {ref}")
    _ensure_provider_key(ref.split("::", 1)[0], tracker)
    return ref


BASIC_AGENT_APPS = ("read_from_file", "write_to_file", "list_directory")


def _install_basic_apps(agent, agent_app_mgr) -> list:
    """Install the basic file apps on a fresh agent; returns the app ids installed."""
    installed = []
    if agent_app_mgr is None:
        return installed
    for app_id in BASIC_AGENT_APPS:
        try:
            result = agent_app_mgr.install_app(agent.agent_id, app_id)
        except Exception as exc:  # an app may be absent from this installation
            print_warning(f"Could not install '{app_id}': {exc}")
            continue
        if result is None:
            continue
        _cli_record(agent.agent_id, "__list_apps__", "installed",
                    f"App installed via operator console ({app_id})",
                    extra={"type": "apps", "app_id": app_id})
        installed.append(app_id)
    if installed:
        print_success(f"Installed basic apps on {agent.agent_id}: {', '.join(installed)}")
    return installed


def _api_server_reachable(config_mgr) -> tuple[bool, str]:
    """Probe the local API server's /health endpoint briefly.

    Returns (reachable, "host:port"). Any failure means not reachable - the
    console only uses this to avoid offering to start a second server.
    """
    try:
        cfg = config_mgr.get_all_config() if config_mgr else {}
    except Exception:  # noqa: BLE001 - a config read failure is just "unknown"
        cfg = {}
    host = str(cfg.get("api_host") or "0.0.0.0")
    port = str(cfg.get("api_port") or "4464")
    connect_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{connect_host}:{port}/health"
    try:
        from urllib.request import urlopen

        with urlopen(url, timeout=1.5):  # noqa: S310 - local health endpoint
            return True, f"{host}:{port}"
    except Exception:  # noqa: BLE001 - unreachable is the answer we want
        return False, f"{host}:{port}"


def _prompt_api_port_change(config_mgr) -> str:
    """Offer to change the API port from Connection Info.

    Returns the port in effect afterwards (the old one unless a valid new one
    was written). The restart hint only appears when a server answers on the
    old port, because a running server keeps the old binding.
    """
    try:
        config = config_mgr.get_all_config() if config_mgr else {}
    except Exception:  # noqa: BLE001 - a config read failure keeps the default
        config = {}
    current = str(config.get("api_port") or "4464")
    if not confirm(f"Change API port? (currently {current})", default=False):
        return current

    def _valid(raw: str) -> str | None:
        try:
            number = int(raw)
        except ValueError:
            return "The port must be a number"
        if not 1 <= number <= 65535:
            return "The port must be between 1 and 65535"
        return None

    answer = str(ask("API port", default=current, validate=_valid)).strip()
    if answer == current:
        print_info(f"API port unchanged ({current})")
        return current
    try:
        number = int(answer)
    except ValueError:
        number = -1
    if not 1 <= number <= 65535:
        print_error(f"Invalid port '{answer}' - keeping {current}")
        return current
    reachable, where = _api_server_reachable(config_mgr)
    config_mgr.set_config("api_port", str(number))
    print_success(f"API port set to {number}")
    if reachable and where.endswith(f":{current}"):
        print_hint("Restart the API server for the new port to take effect")
    return str(number)


def _offer_server_start(config_mgr) -> bool:
    """Offer to start the API server after setup; True = caller should start it."""
    reachable, where = _api_server_reachable(config_mgr)
    if reachable:
        print_info(f"API server already running on {where} - the agent can run goals now")
        return False
    if not confirm("Start the API server now? (an agent needs it to run goals)",
                   default=True):
        print_hint("Later: main menu -> Start server, or `python3 -m cli_service.server`")
        return False
    print_hint("Starting the API server - Ctrl+C stops it and returns to the console")
    return True


def _create_agent_guided() -> bool:
    """Create an agent and walk the newcomer through the setup it needs.

    One block: name -> knobs -> create -> model link (+ key) -> basic apps ->
    server start offer. Returns True when the caller should start the API
    server (the console's Start-server path).
    """
    agent_mgr = CONFIG["agent_mgr"]
    tracker = CONFIG["tracker"]
    name = ask("Agent name", hint="A friendly name for this agent")
    if not name:
        print_warning("Cancelled")
        return False
    cw_input = ask("Context window",
                   default=str(CREATE_AGENT_DEFAULT_CONTEXT_WINDOW),
                   hint="Max tokens for context")
    try:
        cw = int(cw_input)
    except ValueError:
        print_error(f"Invalid number, using {CREATE_AGENT_DEFAULT_CONTEXT_WINDOW}")
        cw = CREATE_AGENT_DEFAULT_CONTEXT_WINDOW
    mpa_input = ask(
        "Past actions limit",
        default=str(CREATE_AGENT_DEFAULT_MAX_PAST_ACTIONS),
        hint="Number of past actions to keep in context (minimum 3)",
    )
    try:
        mpa = int(mpa_input)
    except ValueError:
        print_error(f"Invalid number, using {CREATE_AGENT_DEFAULT_MAX_PAST_ACTIONS}")
        mpa = CREATE_AGENT_DEFAULT_MAX_PAST_ACTIONS
    if mpa < 3:
        print_warning("Minimum is 3, using 3")
        mpa = 3
    agent = agent_mgr.create_agent(name=name, context_window=cw, max_past_actions=mpa)
    _cli_record(agent.agent_id, None, "created",
                f"Agent created via operator console ({name})",
                extra={"type": "agent"})
    print_success(f"Created agent {agent.agent_id} ({name})")
    # Guided follow-up: a fresh agent has no model and no apps, so it
    # cannot run a goal. Offer both setup steps right here instead of
    # sending the newcomer back into the menus.
    if confirm("Link a model now?", default=True):
        _link_primary_model(agent, agent_mgr, tracker)
    if confirm("Install the basic apps (read/write/list) now?", default=True):
        _install_basic_apps(agent, CONFIG.get("agent_app_mgr"))
    return _offer_server_start(CONFIG.get("config_mgr"))


def cmd_get_started() -> bool:
    """One guided path from a fresh install to a runnable agent + server.

    No agents yet -> the full guided create flow. Agents exist -> repair the
    first (or picked) agent's missing model/apps and offer the server start,
    so the entry stays useful after the first run.
    Returns True when the caller should start the API server.
    """
    agent_mgr = CONFIG["agent_mgr"]
    tracker = CONFIG["tracker"]
    agents = agent_mgr.list_agents()
    if not agents:
        return _create_agent_guided()
    if len(agents) == 1:
        agent = agents[0]
    else:
        labels = [f"{a.agent_id} - {a.name}" for a in agents]
        agent = agents[choose(labels, title="Which agent do you want to set up?")]
    print_hint(f"Using existing agent {agent.agent_id} ({agent.name})")
    if not agent.model_ref and confirm("Link a model now?", default=True):
        _link_primary_model(agent, agent_mgr, tracker)
    agent_app_mgr = CONFIG.get("agent_app_mgr")
    if (agent_app_mgr is not None
            and not agent_app_mgr.list_enabled_agent_apps(agent.agent_id)
            and confirm("Install the basic apps (read/write/list) now?",
                        default=True)):
        _install_basic_apps(agent, agent_app_mgr)
    return _offer_server_start(CONFIG.get("config_mgr"))


def _create_provider_guided(tracker) -> Optional[str]:
    """Create a provider from the console: name, URL, key, models, headers.

    Mirrors ``POST /providers`` defaults (bearer auth, /chat/completions, the
    default body template) and the same target validation (#183), so a
    console-made provider behaves exactly like an API-made one. Returns the
    provider name on success.
    """
    from endpoint.models import ProviderRecord
    from endpoint.providers import DEFAULT_BODY_TEMPLATE, validate_provider_target

    name = str(ask("Provider name", hint="e.g. opencode-go")).strip()
    if not name:
        print_warning("Cancelled")
        return None
    if any(p.name == name for p in tracker.list_providers()):
        print_warning(f"Provider '{name}' already exists - use Set API key / Manage models")
        return None
    base_url = str(ask("Base URL", default="https://api.openai.com/v1",
                       hint="e.g. https://opencode.ai/zen/go/v1")).strip()
    endpoint_path = str(ask("Endpoint path", default="/chat/completions")).strip() \
        or "/chat/completions"
    try:
        validate_provider_target(base_url, endpoint_path)
    except ValueError as exc:
        print_error(f"Invalid provider target: {exc}")
        return None
    models_raw = str(ask("Models",
                         hint="comma-separated model ids, e.g. gpt-4o-mini or beam-contributor")
                     ).strip()
    models = {m.strip(): m.strip() for m in models_raw.split(",") if m.strip()}
    if not models:
        print_warning("No models given - cancelled (a provider without models is unusable)")
        return None
    api_key = ask_secret("API key", hint="stored in the database; leave empty to set it later")
    headers: dict[str, str] = {}
    if confirm("Add a custom header? (some providers require one, e.g. x-opencode-session)",
               default=False):
        header_name = str(ask("Header name", hint="e.g. x-opencode-session")).strip()
        if header_name:
            header_value = ask_secret(f"Value for {header_name}",
                                      hint="never shown again").strip()
            if header_value:
                headers[header_name] = header_value
    record = ProviderRecord(
        name=name,
        api_key=api_key.strip() or None,
        base_url=base_url,
        endpoint_path=endpoint_path,
        models=models,
        active_models={},
        headers_template=headers,
        auth_type="bearer",
        body_template=DEFAULT_BODY_TEMPLATE,
        is_streaming=False,
        is_active=False,
    )
    tracker.save_provider(record)
    print_success(f"Provider '{name}' created ({len(models)} model(s)"
                  + (f", {len(headers)} header(s)" if headers else "") + ")")
    print_hint("Next: Test model - it catches a missing header before your first run")
    return name


def cmd_providers_menu() -> None:
    tracker = CONFIG["tracker"]

    while True:
        print_header("Provider Management", "Main > Providers")

        providers = tracker.list_providers()
        if providers:
            rows = []
            for p in providers:
                status = "●" if (any(p.active_models.values()) or p.is_active) else "○"
                key = "SET" if p.api_key else "NO KEY"
                rows.append([status, p.name, key])
            status_w = max(cell_len(r[0]) for r in rows)
            print_table(
                ["", "Provider", "API Key"],
                rows,
                col_widths=[status_w],
                justify=["center"],
            )
        else:
            print_warning("No providers configured")
            print_hint("Run 'Initialize database' from main menu first")

        print_empty()
        choice = choose(
            [
                "Show details",
                "Set API key",
                "Manage models",
                "Test model",
                "Delete provider",
                "Add provider",
                "Back to main menu",
            ],
            title="Select an action",
            default=5 if not providers else 6,
            hint="Manage or configure providers for LLM access",
        )

        if choice == 6:
            return

        if choice == 0:
            p, _ = _pick_provider(tracker, "Select provider to inspect")
            if not p:
                continue

            active_m = ', '.join(m for m, ok in p.active_models.items() if ok) if p.active_models else 'none'
            console.print(Panel(
                Text(f"  URL:            {p.base_url}{p.endpoint_path}\n"
                     f"  Auth type:      {p.auth_type}\n"
                     f"  API key set:    {'Yes' if p.api_key else 'No'}\n"
                     f"  Registered:     {', '.join(p.models) if p.models else 'none'}\n"
                     f"  Active models:  {active_m}\n"
                     f"  Streaming:      {'Yes' if p.is_streaming else 'No'}\n"
                     f"  Active:         {'Yes' if p.is_active else 'No'}"),
                title=f"[bold cyan]{p.name}[/bold cyan]",
                box=rich_box.ROUNDED,
                border_style="cyan",
                padding=(1, 2),
            ))
            pause()

        elif choice == 1:
            p, name = _pick_provider(tracker, "Select provider to set API key")
            if not p:
                continue

            key = ask_secret("API Key", hint="This key is stored in the database")
            if not key:
                print_warning("Cancelled")
                continue
            p.api_key = key
            tracker.save_provider(p)
            print_success(f"API key set for {name}")

        elif choice == 2:
            p, name = _pick_provider(tracker, "Select provider to manage models")
            if not p:
                continue
            cmd_models_menu(tracker, p)

        elif choice == 3:
            p, name = _pick_provider(tracker, "Select provider to test")
            if not p:
                continue

            if not p.models:
                print_warning("No models configured for this provider")
                pause()
                continue

            model_list = list(p.models.items())
            model_choices = [
                f"{mname} ({mid}){' [active]' if p.active_models.get(mname) else ''}"
                for mname, mid in model_list
            ]
            idx = choose(
                model_choices,
                title=f"Models for {name}",
                hint="Select a model to run a test request",
            )

            test_name, test_id = model_list[idx]
            print_empty()
            print_info(f"Testing {name}/{test_name}...")

            from endpoint.manager import EndpointManager
            # Issue #300: hand the encrypted log service over so provider
            # instances share it instead of opening a plaintext logger on
            # the same path (which would unlink the encrypted audit log).
            _log_svc = CONFIG.get("log_service")
            mgr = EndpointManager(tracker=tracker, log_service=_log_svc)

            with spinner("Testing model") as progress:
                task = progress.add_task("", total=None)
                try:
                    result = mgr.test_model(name, test_name)
                    progress.stop()
                    if result["available"]:
                        print_success(
                            f"PASSED  latency={result['latency_ms']:.0f}ms  "
                            f"output_tokens={result['output_tokens']}"
                        )
                    else:
                        print_error(f"FAILED: {result.get('error')}")
                except Exception as e:
                    progress.stop()
                    print_error(f"Error: {e}")

            pause()

        elif choice == 4:
            p, name = _pick_provider(tracker, "Select provider to DELETE")
            if not p:
                continue

            if confirm(f"DELETE '{name}' permanently?", default=False):
                tracker._svc.execute(
                    "DELETE FROM providers WHERE name = ?", (name,)
                )
                print_success(f"Deleted provider: {name}")
            else:
                print_warning("Cancelled")
            pause()

        elif choice == 5:
            _create_provider_guided(tracker)
            pause()


def cmd_agents_menu() -> bool:
    agent_mgr = CONFIG["agent_mgr"]
    tracker = CONFIG["tracker"]

    while True:
        print_header("Agent Management", "Main > Agents")

        agents = agent_mgr.list_agents()
        if agents:
            rows = []
            agent_app_mgr = CONFIG.get("agent_app_mgr")
            for a in agents:
                primary = a.model_ref or "-"
                backup = a.backup_model_ref or "-"
                cw_flag = "On" if a.show_context_window else "Off"
                can_change = "Allowed" if a.agent_can_change_max_past_actions else "Disallowed"
                notes_flag = "On" if a.show_notes else "Off"
                diary_flag = "On" if a.show_diary else "Off"
                time_flag = "On" if getattr(a, "show_time", True) else "Off"
                rows.append([a.agent_id, a.name, str(a.context_window), str(a.max_past_actions), can_change, cw_flag, notes_flag, diary_flag, time_flag, primary, backup])
            print_table(
                ["ID", "Name", "Context Window", "Past Actions", "Agent Edit PA", "CW Tab", "Notes", "Diary", "Time", "Model Ref", "Backup Ref"],
                rows,
            )
            if agent_app_mgr:
                for a in agents:
                    if not agent_app_mgr.list_enabled_agent_apps(a.agent_id):
                        print_warning(f"Agent '{a.name}' has no apps configured — its tools are extremely limited")
                    if (a.context_window or 0) < 16384:
                        print_warning(f"Agent '{a.name}' context window is {a.context_window} — too small for complex tasks")
        else:
            print_warning("No agents configured")

        print_empty()
        choice = choose(
            [
                "Add agent",
                "Edit context window",
                "Edit past actions limit",
                "Toggle context window tab",
                "Toggle agent can change past actions limit",
                "Toggle notes tab",
                "Toggle diary feature",
                "Toggle time tab",
                "View diary entries",
                "Link primary model",
                "Link backup model",
                "Delete agent",
                "Back to main menu",
            ],
            title="Select an action",
            default=12,
            hint="Manage autonomous agents",
        )

        if choice == 12:
            return False

        if choice == 0:
            if _create_agent_guided():
                return True

        elif choice == 1:
            agents = agent_mgr.list_agents()
            if not agents:
                print_warning("No agents")
                pause()
                continue
            alist = [f"{a.agent_id} — {a.name} (cw={a.context_window})" for a in agents]
            aidx = choose(alist, title="Select agent to edit context window")
            agent = agents[aidx]
            cw_input = ask(
                "Context window",
                default=str(agent.context_window),
                hint="Max tokens for this agent's context",
            )
            try:
                cw = int(cw_input)
            except ValueError:
                print_error("Invalid number")
                continue
            agent_mgr.update_agent(agent.agent_id, context_window=cw)
            _cli_record(agent.agent_id, "__context_window__", "flags_set",
                        "Agent context_window changed via operator console",
                        extra={"type": "agent", "fields": ["context_window"]})
            print_success(f"Updated {agent.agent_id} context window → {cw}")

        elif choice == 2:
            agents = agent_mgr.list_agents()
            if not agents:
                print_warning("No agents")
                pause()
                continue
            alist = [f"{a.agent_id} — {a.name} (past_actions={a.max_past_actions})" for a in agents]
            aidx = choose(alist, title="Select agent to edit past actions limit")
            agent = agents[aidx]
            mpa_input = ask(
                "Past actions limit",
                default=str(agent.max_past_actions),
                hint="Number of past actions kept in context (minimum 3)",
            )
            try:
                mpa = int(mpa_input)
            except ValueError:
                print_error("Invalid number")
                continue
            if mpa < 3:
                print_warning("Minimum is 3, using 3")
                mpa = 3
            agent_mgr.update_agent(agent.agent_id, max_past_actions=mpa)
            _cli_record(agent.agent_id, "__past_actions__", "flags_set",
                        "Agent max_past_actions changed via operator console",
                        extra={"type": "agent", "fields": ["max_past_actions"]})
            print_success(f"Updated {agent.agent_id} past actions limit → {mpa}")

        elif choice == 3:
            agents = agent_mgr.list_agents()
            if not agents:
                print_warning("No agents")
                pause()
                continue
            alist = [f"{a.agent_id} — {a.name} (tab={'ON' if a.show_context_window else 'OFF'})" for a in agents]
            aidx = choose(alist, title="Select agent to toggle context window tab")
            agent = agents[aidx]
            new_val = not agent.show_context_window
            agent_mgr.update_agent(agent.agent_id, show_context_window=new_val)
            _cli_record(agent.agent_id, "__context_window__", "flags_set",
                        f"Agent show_context_window set to {new_val} via operator console",
                        extra={"type": "agent", "fields": ["show_context_window"]})
            status = "ON" if new_val else "OFF"
            print_success(f"Context window tab for '{agent.name}' → {status}")

        elif choice == 4:
            agents = agent_mgr.list_agents()
            if not agents:
                print_warning("No agents")
                pause()
                continue
            alist = [f"{a.agent_id} — {a.name} (edit={'YES' if a.agent_can_change_max_past_actions else 'no'})" for a in agents]
            aidx = choose(alist, title="Select agent to toggle can change past actions")
            agent = agents[aidx]
            new_val = not agent.agent_can_change_max_past_actions
            agent_mgr.update_agent(agent.agent_id, agent_can_change_max_past_actions=new_val)
            _cli_record(agent.agent_id, None, "flags_set",
                        f"Agent agent_can_change_max_past_actions set to {new_val} via operator console",
                        extra={"type": "agent", "fields": ["agent_can_change_max_past_actions"]})
            status = "YES" if new_val else "no"
            print_success(f"Agent '{agent.name}' can change past actions limit → {status}")

        elif choice == 5:
            agents = agent_mgr.list_agents()
            if not agents:
                print_warning("No agents")
                pause()
                continue
            alist = [f"{a.agent_id} — {a.name} (notes={'ON' if a.show_notes else 'OFF'})" for a in agents]
            aidx = choose(alist, title="Select agent to toggle notes tab")
            agent = agents[aidx]
            new_val = not agent.show_notes
            agent_mgr.update_agent(agent.agent_id, show_notes=new_val)
            _cli_record(agent.agent_id, "__notes__", "flags_set",
                        f"Agent show_notes set to {new_val} via operator console",
                        extra={"type": "agent", "fields": ["show_notes"]})
            status = "ON" if new_val else "OFF"
            print_success(f"Notes tab for '{agent.name}' → {status}")

        elif choice == 6:
            agents = agent_mgr.list_agents()
            if not agents:
                print_warning("No agents")
                pause()
                continue
            alist = [f"{a.agent_id} — {a.name} (diary={'ON' if a.show_diary else 'OFF'})" for a in agents]
            aidx = choose(alist, title="Select agent to toggle diary feature")
            agent = agents[aidx]
            new_val = not agent.show_diary
            agent_mgr.update_agent(agent.agent_id, show_diary=new_val)
            _cli_record(agent.agent_id, "__diary__", "flags_set",
                        f"Agent show_diary set to {new_val} via operator console",
                        extra={"type": "agent", "fields": ["show_diary"]})
            status = "ON" if new_val else "OFF"
            print_success(f"Diary feature for '{agent.name}' → {status}")

        elif choice == 7:
            agents = agent_mgr.list_agents()
            if not agents:
                print_warning("No agents")
                pause()
                continue
            alist = [f"{a.agent_id} — {a.name} (time={'ON' if getattr(a, 'show_time', True) else 'OFF'})" for a in agents]
            aidx = choose(alist, title="Select agent to toggle time tab")
            agent = agents[aidx]
            new_val = not getattr(agent, "show_time", True)
            agent_mgr.update_agent(agent.agent_id, show_time=new_val)
            _cli_record(agent.agent_id, "__time__", "flags_set",
                        f"Agent show_time set to {new_val} via operator console",
                        extra={"type": "agent", "fields": ["show_time"]})
            status = "ON" if new_val else "OFF"
            print_success(f"Time tab for '{agent.name}' → {status}")

        elif choice == 8:
            agents = agent_mgr.list_agents()
            if not agents:
                print_warning("No agents")
                pause()
                continue
            alist = [f"{a.agent_id} — {a.name}" for a in agents]
            aidx = choose(alist, title="Select agent to view diary")
            agent = agents[aidx]
            diary_svc = CONFIG.get("diary_svc")
            if not diary_svc:
                print_warning("Diary service not initialized")
                pause()
                continue
            entries = diary_svc.list_entries(agent.agent_id)
            if not entries:
                print_warning("No diary entries for this agent")
                pause()
                continue
            from cli_service.display import print_table as _pt
            rows = []
            for e in entries:
                rows.append([e.date, e.content[:80] + ("..." if len(e.content) > 80 else ""), e.updated_at or ""])
            _pt(["Date", "Content", "Updated"], rows, title=f"Diary — {agent.name}")
            pause()

        elif choice == 9:
            agents = agent_mgr.list_agents()
            if not agents:
                print_warning("No agents")
                pause()
                continue
            alist = [f"{a.agent_id} — {a.name}" for a in agents]
            aidx = choose(alist, title="Select agent to link primary model")
            _link_primary_model(agents[aidx], agent_mgr, tracker)

        elif choice == 10:
            agents = agent_mgr.list_agents()
            if not agents:
                print_warning("No agents")
                pause()
                continue
            alist = [f"{a.agent_id} — {a.name}" for a in agents]
            aidx = choose(alist, title="Select agent to link backup model")
            agent = agents[aidx]
            ref = _pick_model_ref(tracker, "Backup model")
            if ref is None:
                continue
            agent_mgr.update_agent(agent.agent_id, backup_model_ref=ref)
            _cli_record(agent.agent_id, None, "flags_set",
                        "Agent backup model changed via operator console",
                        extra={"type": "agent", "fields": ["backup_model_ref"]})
            print_success(f"Linked {agent.agent_id} backup → {ref}")

        elif choice == 11:
            agents = agent_mgr.list_agents()
            if not agents:
                print_warning("No agents")
                pause()
                continue
            alist = [f"{a.agent_id} — {a.name}" for a in agents]
            aidx = choose(alist, title="Select agent to DELETE")
            agent = agents[aidx]
            if confirm(f"DELETE agent '{agent.name}' ({agent.agent_id}) permanently?", default=False):
                # Issue #514: same shared cascade as the REST route — remove
                # the whole agent-scoped world, not just the agents row.
                _cli_record(agent.agent_id, None, "deleted",
                            "Agent deleted via operator console",
                            extra={"type": "agent"})
                agent_mgr.delete_agent_cascade(agent.agent_id)
                print_success(f"Deleted agent: {agent.agent_id}")
            else:
                print_warning("Cancelled")


def cmd_apps_menu() -> None:
    app_registry = CONFIG["app_registry"]
    agent_app_mgr = CONFIG["agent_app_mgr"]
    agent_mgr = CONFIG["agent_mgr"]

    while True:
        print_header("App Management", "Main > Apps")

        apps = app_registry.list_apps()
        agents = agent_mgr.list_agents() if agent_mgr else []

        if apps:
            rows = []
            for a in apps:
                icon = a.icon or "◆"
                if cell_len(icon) != 2:
                    icon = "●" if a.is_available else "○"
                rows.append([icon, a.app_id, a.name, a.version, a.author])
            print_table(
                ["", "App ID", "Name", "Version", "Author"],
                rows,
                title="Registered Apps",
            )
        else:
            print_warning("No apps registered in the system")
            print_hint("Apps are auto-discovered from the apps/ directory")

        print_empty()
        choice = choose(
            [
                "Show app details",
                "Install app for an agent",
                "Uninstall app from an agent",
                "Toggle enable/disable for an agent",
                "List apps installed for an agent",
                "Configure app for an agent",
                "Toggle tab persistence",
                "Rescan apps directory",
                "Back to main menu",
            ],
            title="Select an action",
            default=7,
            hint="Manage agent applications and tools",
        )

        if choice == 8:
            return

        if choice == 0:
            if not apps:
                print_warning("No apps registered")
                pause()
                continue
            alist = [f"{a.app_id} — {a.name} (v{a.version})" for a in apps]
            aidx = choose(alist, title="Select an app to inspect")
            app = apps[aidx]

            import json
            manifest = {}
            if app.manifest:
                try:
                    manifest = json.loads(app.manifest)
                except (json.JSONDecodeError, TypeError):
                    pass

            params = manifest.get("parameters", [])
            outputs = manifest.get("outputs", [])

            lines = [
                f"  ID:             {app.app_id}",
                f"  Name:           {app.name}",
                f"  Description:    {app.description}",
                f"  Version:        {app.version}",
                f"  Author:         {app.author}",
                f"  Type:           {app.type}",
                f"  Available:      {'Yes' if app.is_available else 'No'}",
                # Issue #479: requires_confirmation / timeout_seconds are
                # advisory metadata only — neither dispatch path enforces
                # them, so do not present them as guarantees.
                f"  Directory:      {app.directory or '—'}",
            ]
            if params:
                param_lines = [f"    {p.get('name', '?')} ({p.get('type', 'string')}){' *' if p.get('required') else ''} — {p.get('description', '')}" for p in params]
                lines.append(f"  Parameters ({len(params)}):")
                lines.extend(param_lines)
            if outputs:
                out_lines = [f"    {o.get('name', '?')} ({o.get('type', 'string')}) — {o.get('description', '')}" for o in outputs]
                lines.append(f"  Outputs ({len(outputs)}):")
                lines.extend(out_lines)

            console.print(Panel(
                Text("\n".join(lines)),
                title=f"[bold cyan]{app.name}[/bold cyan]",
                box=rich_box.ROUNDED,
                border_style="cyan",
                padding=(1, 2),
            ))
            pause()

        elif choice == 1:
            if not apps:
                print_warning("No apps registered")
                pause()
                continue
            avail_apps = [a for a in apps if a.is_available]
            if not avail_apps:
                print_warning("No available apps to install")
                pause()
                continue
            if not agents:
                print_warning("No agents created yet. Create an agent first.")
                pause()
                continue

            alist = [f"{a.app_id} — {a.name}" for a in avail_apps]
            aidx = choose(alist, title="Select app to install")
            app = avail_apps[aidx]

            glist = [f"{g.agent_id} — {g.name}" for g in agents]
            gidx = choose(glist, title=f"Install '{app.name}' on which agent?")
            agent = agents[gidx]

            result = agent_app_mgr.install_app(agent.agent_id, app.app_id)
            if result is None:
                print_warning(f"App '{app.app_id}' is already installed for '{agent.name}'")
            else:
                _cli_record(agent.agent_id, "__list_apps__", "installed",
                            f"App installed via operator console ({app.app_id})",
                            extra={"type": "apps", "app_id": app.app_id})
                print_success(f"Installed '{app.name}' on '{agent.name}'")
            pause()

        elif choice == 2:
            if not agents:
                print_warning("No agents created yet.")
                pause()
                continue

            glist = [f"{g.agent_id} — {g.name}" for g in agents]
            gidx = choose(glist, title="Select agent to uninstall from")
            agent = agents[gidx]

            installed = agent_app_mgr.list_agent_apps(agent.agent_id)
            if not installed:
                print_warning(f"No apps installed for '{agent.name}'")
                pause()
                continue

            ilist = [f"{i.app_id}" for i in installed]
            iidx = choose(ilist, title=f"Select app to uninstall from '{agent.name}'")
            target = installed[iidx]

            if confirm(f"Uninstall '{target.app_id}' from '{agent.name}'?", default=False):
                agent_app_mgr.uninstall_app(agent.agent_id, target.app_id)
                _cli_record(agent.agent_id, "__list_apps__", "uninstalled",
                            f"App uninstalled via operator console ({target.app_id})",
                            extra={"type": "apps", "app_id": target.app_id})
                print_success(f"Uninstalled '{target.app_id}' from '{agent.name}'")
            else:
                print_warning("Cancelled")
            pause()

        elif choice == 3:
            if not agents:
                print_warning("No agents created yet.")
                pause()
                continue

            glist = [f"{g.agent_id} — {g.name}" for g in agents]
            gidx = choose(glist, title="Select agent to toggle app")
            agent = agents[gidx]

            installed = agent_app_mgr.list_agent_apps(agent.agent_id)
            if not installed:
                print_warning(f"No apps installed for '{agent.name}'")
                pause()
                continue

            ilist = [f"{'●' if i.is_enabled else '○'} {i.app_id}" for i in installed]
            iidx = choose(ilist, title=f"Select app to toggle for '{agent.name}'")
            target = installed[iidx]

            if target.is_enabled:
                agent_app_mgr.disable_app(agent.agent_id, target.app_id)
                _cli_record(agent.agent_id, "__list_apps__", "disabled",
                            f"App disabled via operator console ({target.app_id})",
                            extra={"type": "apps", "app_id": target.app_id})
                print_success(f"Disabled '{target.app_id}' for '{agent.name}'")
            else:
                agent_app_mgr.enable_app(agent.agent_id, target.app_id)
                _cli_record(agent.agent_id, "__list_apps__", "enabled",
                            f"App enabled via operator console ({target.app_id})",
                            extra={"type": "apps", "app_id": target.app_id})
                print_success(f"Enabled '{target.app_id}' for '{agent.name}'")
            pause()

        elif choice == 4:
            if not agents:
                print_warning("No agents created yet.")
                pause()
                continue

            glist = [f"{g.agent_id} — {g.name}" for g in agents]
            gidx = choose(glist, title="Select agent to list apps")
            agent = agents[gidx]

            installed = agent_app_mgr.list_agent_apps(agent.agent_id)
            if not installed:
                print_warning(f"No apps installed for '{agent.name}'")
            else:
                rows = []
                for i in installed:
                    status = "● enabled" if i.is_enabled else "○ disabled"
                    rows.append([i.app_id, status])
                print_table(
                    ["App ID", "Status"],
                    rows,
                    title=f"Apps installed for '{agent.name}' ({agent.agent_id})",
                )
            pause()

        elif choice == 5:
            if not agents:
                print_warning("No agents created yet.")
                pause()
                continue

            glist = [f"{g.agent_id} — {g.name}" for g in agents]
            gidx = choose(glist, title="Select agent to configure")
            agent = agents[gidx]

            import json as _json

            installed = agent_app_mgr.list_agent_apps(agent.agent_id)
            if not installed:
                print_warning(f"No apps installed for '{agent.name}'")
                pause()
                continue

            ilist = [f"{i.app_id}" for i in installed]
            iidx = choose(ilist, title=f"Select app to configure for '{agent.name}'")
            target = installed[iidx]

            app_record = app_registry.get_app(target.app_id)
            config_schema = []
            # Issue #477: honor the documented handler-level dynamic schema
            # hook first; the static manifest is only the fallback.
            try:
                tab_mgr = CONFIG.get("app_tab_mgr")
                handler = (tab_mgr._handlers or {}).get(target.app_id) if tab_mgr else None
                dynamic = handler.get_config_schema() if handler is not None else []
                if dynamic:
                    config_schema = dynamic
            except Exception:
                pass
            if not config_schema and app_record and app_record.manifest:
                try:
                    m = _json.loads(app_record.manifest) if isinstance(app_record.manifest, str) else app_record.manifest
                    config_schema = m.get("config_schema", [])
                except (_json.JSONDecodeError, TypeError):
                    pass

            if not config_schema:
                print_warning(f"App '{target.app_id}' has no configurable settings")
                pause()
                continue

            current_config = {}
            if target.config:
                try:
                    current_config = _json.loads(target.config) if isinstance(target.config, str) else target.config
                except (_json.JSONDecodeError, TypeError):
                    current_config = {}

            print_info(f"Configuring '{target.app_id}' for '{agent.name}'")
            values = {}
            for field in config_schema:
                fname = field.get("name", "")
                ftype = field.get("type", "string")
                flabel = field.get("label", fname)
                fdesc = field.get("description", "")
                freq = field.get("required", False)
                fdefault = field.get("default")
                current = current_config.get(fname, fdefault)

                prompt = flabel
                if freq:
                    prompt += " *"
                if fdesc:
                    prompt += f" ({fdesc})"

                if ftype == "boolean":
                    # Issue #565: confirm lives in cli_service.prompts (already
                    # imported at module scope); cli_service.display has none.
                    val = confirm(prompt, default=bool(current) if current is not None else False)
                elif ftype == "integer":
                    default_str = str(current) if current is not None else ""
                    raw = input(f"  {prompt}: ") if True else ""
                    if not raw and current is not None:
                        val = current
                    else:
                        try:
                            val = int(raw)
                        except (ValueError, TypeError):
                            val = current if current is not None else 0
                else:
                    default_str = str(current) if current is not None else ""
                    raw = input(f"  {prompt} [{default_str}]: ").strip()
                    if not raw and current is not None:
                        val = current
                    else:
                        val = raw or default_str

                values[fname] = val

            if confirm("Save configuration?", default=True):
                agent_app_mgr.set_app_config(agent.agent_id, target.app_id, _json.dumps(values))
                _cli_record(agent.agent_id, "__list_apps__", "config_set",
                            f"App config changed via operator console ({target.app_id})",
                            extra={"type": "apps", "app_id": target.app_id})
                print_success(f"Configuration saved for '{target.app_id}' on '{agent.name}'")
            else:
                print_warning("Cancelled")
            pause()

        elif choice == 6:
            if not agents:
                print_warning("No agents created yet.")
                pause()
                continue

            glist = [f"{g.agent_id} — {g.name}" for g in agents]
            gidx = choose(glist, title="Select agent to manage tabs")
            agent = agents[gidx]

            app_tab_mgr = CONFIG.get("app_tab_mgr")
            if app_tab_mgr is None:
                print_warning("Tab manager not available in this context")
                pause()
                continue

            tabs = app_tab_mgr.list_open_apps(agent.agent_id)
            if not tabs:
                print_warning(f"No open tabs for '{agent.name}'")
                pause()
                continue

            tlist = [
                f"{'📌' if t.is_persistent else '  '} {t.app_id} ({t.tab_label or 'no label'})"
                for t in tabs
            ]
            tidx = choose(tlist, title=f"Select tab to toggle persistence for '{agent.name}'")
            target = tabs[tidx]

            new_val = not target.is_persistent
            app_tab_mgr.set_tab_persistence(target.id, new_val, agent_id=target.agent_id)
            app_tab_mgr.refresh_interface(target.id, agent_id=target.agent_id)
            _cli_record(target.agent_id, target.app_id, "persistence_set",
                        f"Tab persistence set to {new_val} via operator console ({target.id})",
                        extra={"type": "tabs", "tab_id": target.id,
                               "is_persistent": bool(new_val)})
            status = "persistent" if new_val else "closable"
            print_success(f"Tab '{target.app_id}' is now {status}")
            pause()

        elif choice == 7:
            app_tab_mgr = CONFIG.get("app_tab_mgr")
            if app_tab_mgr is not None:
                app_tab_mgr.scan_app_handlers(str(APPS_DIR))
            count = len(app_registry.scan_apps_directory(str(APPS_DIR)))
            print_success(f"Rescanned apps directory. Found {count} apps.")
            pause()


def cmd_models_menu(tracker, provider) -> None:
    while True:
        print_header(
            f"Models for {provider.name}",
            f"Main > Providers > {provider.name} > Models",
        )

        items = list(provider.models.items())
        if items:
            rows = []
            for i, (mname, mid) in enumerate(items):
                flag = "●" if provider.active_models.get(mname) else "○"
                rows.append([flag, mname, mid])
            status_w = max(cell_len(r[0]) for r in rows)
            print_table(
                ["", "Name", "Model ID"],
                rows,
                col_widths=[status_w],
                justify=["center"],
            )
        else:
            print_warning("No models configured")

        print_empty()
        choice = choose(
            ["Add model", "Remove model", "Back"],
            title="Model management",
            default=2,
            hint="Add, remove, or toggle models for this provider",
        )

        if choice == 2:
            tracker.save_provider(provider)
            return

        if choice == 0:
            mname = ask(
                "Model name",
                hint="e.g. gpt-4o, claude-sonnet-4-20250514",
            )
            if not mname:
                print_warning("Cancelled")
                continue

            if mname in provider.models:
                print_warning(f"Model '{mname}' already exists")
                pause()
                continue

            mid = ask(
                "Model ID",
                default=mname,
                hint="The API model identifier (usually same as name)",
            )
            provider.models[mname] = mid or mname
            tracker.save_provider(provider)
            print_success(f"Added {mname} → {mid or mname}")

        elif choice == 1:
            items = list(provider.models.items())
            if not items:
                print_warning("No models to remove")
                pause()
                continue

            model_choices = [f"{mname} ({mid})" for mname, mid in items]
            idx = choose(
                model_choices,
                title="Select model to remove",
                hint="This removes the model configuration",
            )
            removed_name, removed_id = items[idx]
            del provider.models[removed_name]
            provider.active_models.pop(removed_name, None)
            tracker.save_provider(provider)
            print_success(f"Removed {removed_name} ({removed_id})")


def _display_host(raw_host: str) -> str:
    return "localhost" if raw_host in ("0.0.0.0", "::", "") else raw_host


def _get_lan_ip() -> Optional[str]:
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.1)
        s.connect(("10.254.254.254", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return None


def _make_passkey(raw_host: str, port: str, username: str, password: str) -> str:
    import base64, json
    blob = json.dumps({
        "host": raw_host, "port": int(port), "username": username, "password": password,
        "encryption_available": True,
    }, separators=(",", ":"))
    return base64.urlsafe_b64encode(blob.encode()).decode()


def _resolve_frontend_password(config_mgr, username: str) -> Optional[str]:
    """Return the frontend login password, generating one only on request.

    Generating a password also rotates ``api_users.hashed_password`` for
    ``username`` - i.e. it *changes the login password*. It used to happen
    silently on merely opening the panel; it now asks first (Q22). Returns
    None when no password exists and the user declined to create one.
    """
    password = config_mgr.get_config("frontend_password")
    if password:
        return password
    if not confirm(
        "No frontend password is set. Generate one now? "
        "(it becomes the login password)", default=True,
    ):
        print_hint("Nothing generated - the passkey and QR code need a password.")
        return None
    import secrets
    import base64 as _b64
    password = _b64.b64encode(secrets.token_bytes(12)).decode()
    config_mgr._svc.execute(
        "INSERT OR REPLACE INTO api_config (key, value) VALUES (?, ?)",
        ("frontend_password", password),
    )
    from api_service.database import hash_password
    config_mgr._svc.execute(
        "UPDATE api_users SET hashed_password = ? WHERE username = ?",
        (hash_password(password), username),
    )
    print_info(f"Generated a new frontend password - it is now the "
               f"login password for '{username}'")
    return password


def cmd_connection_info() -> None:
    config_mgr = CONFIG["config_mgr"]
    config = config_mgr.get_all_config()
    raw_host = config.get("api_host", "0.0.0.0")
    port = config.get("api_port", "4464")
    display_host = _display_host(raw_host)
    lan_ip = _get_lan_ip()

    row = config_mgr._svc.query_one(
        "SELECT username FROM api_users ORDER BY id LIMIT 1"
    )
    if not row:
        print_error("No user found. Run init first.")
        pause()
        return

    username = row["username"]
    password = _resolve_frontend_password(config_mgr, username)
    if password is None:
        pause()
        return

    port = _prompt_api_port_change(config_mgr)
    b64 = _make_passkey(raw_host, port, username, password)

    print_empty()
    host_label = f"{lan_ip}:{port}" if lan_ip else f"{display_host}:{port}"
    parts = [
        ("\n", ""),
        (f"  {'Host:':<12}", "bold"), (f"{host_label}\n", ""),
    ]
    if lan_ip:
        parts.append((f"    (also http://localhost:{port})\n", "dim"))
    parts += [
        (f"  {'Port:':<12}", "bold"), (f"{port}\n", ""),
        (f"  {'Username:':<12}", "bold"), (f"{username}\n", ""),
        (f"  {'Password:':<12}", "bold"), (f"{password}\n", ""),
        ("\n", ""),
        ("  Passkey", "bold"), ("  (click to select & copy)\n", "dim"),
        (f"  {b64}\n", "bold green"),
    ]
    lines = Text.assemble(*parts)

    console.print(Panel(
        lines,
        title="[bold cyan]Connection Info[/bold cyan]",
        box=rich_box.DOUBLE,
        border_style="cyan",
        padding=(1, 3),
    ))

    if confirm("Copy passkey to clipboard?"):
        if _copy_to_clipboard(b64):
            print_success("Copied passkey to clipboard")
        else:
            print_warning("Could not copy to clipboard")
            print_hint("Select the passkey text above and copy manually")

    if confirm("Start QR code server (60s)?", default=False):
        print_empty()
        _start_qr_server(raw_host, port, username, password, display_host, lan_ip)


def _start_qr_server(raw_host: str, port_raw: str, username: str, password: str, display_host: str, lan_ip: str | None) -> None:
    port = int(port_raw)
    import json
    import base64
    import io
    import time
    import secrets
    import qrcode
    from http.server import HTTPServer, BaseHTTPRequestHandler

    blob = json.dumps({
        "host": raw_host, "port": port, "username": username, "password": password,
        "encryption_available": True,
    }, separators=(",", ":"))
    passkey_b64 = base64.urlsafe_b64encode(blob.encode()).decode()

    # The passkey is a live login password (issue #188). Never put it in the
    # served HTML and never serve it from an unguessable-path-free URL: gate
    # the whole page (and the QR image, which encodes the same credential)
    # behind a fresh, random, per-session token. Every other request is a 404.
    qr_token = secrets.token_urlsafe(24)
    page_path = f"/qr/{qr_token}"
    qr_path = f"{page_path}/qr.png"

    qr_img = qrcode.make(passkey_b64)
    buf = io.BytesIO()
    qr_img.save(buf, format="PNG")
    qr_bytes = buf.getvalue()

    primary_host = lan_ip if lan_ip else display_host

    def _make_html(remaining: int) -> str:
        return f"""<!DOCTYPE html>
<html>
<head>
  <title>Cognithor — QR Code</title>
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <style>
    * {{ margin: 0; padding: 0; box-sizing: border-box; }}
    body {{ font-family: 'Courier New', monospace; background: #0d1117; color: #b7e1fa; display: flex; justify-content: center; align-items: center; min-height: 100vh; }}
    .card {{ background: #161b22; border: 1px solid #30363d; border-radius: 12px; padding: 2.5rem; text-align: center; max-width: 480px; width: 90%; }}
    h1 {{ color: #00d4ff; font-size: 1.8rem; margin-bottom: 0.3rem; }}
    .sub {{ color: #8b949e; margin-bottom: 1.5rem; }}
    .qr {{ margin: 1.5rem 0; }}
    .qr img {{ width: 280px; height: 280px; border-radius: 8px; }}
    .label {{ color: #8b949e; font-size: 0.8rem; margin-top: 1rem; }}
    .passkey {{ color: #3fb950; word-break: break-all; font-size: 0.75rem; margin: 0.5rem 0; background: #0d1117; padding: 0.8rem; border-radius: 6px; cursor: pointer; user-select: all; }}
    .passkey:hover {{ background: #1c2333; }}
    .info {{ color: #8b949e; font-size: 0.75rem; margin-top: 0.5rem; }}
    .timer {{ color: #f0883e; font-size: 0.9rem; font-weight: bold; margin-top: 0.8rem; }}
    .toast {{ opacity: 0; transition: opacity 0.3s; color: #3fb950; font-size: 0.8rem; margin-top: 0.3rem; }}
    .toast.show {{ opacity: 1; }}
    .gone {{ display: none; }}
  </style>
</head>
<body>
  <div class="card" id="card">
    <h1>◈ Cognithor</h1>
    <p class="sub">Scan to connect your frontend</p>
    <div class="qr"><img src="{qr_path}" alt="QR Code" /></div>
    <p class="label">Server</p>
    <p class="info">http://{primary_host}:{port}</p>
    <p class="timer" id="timer">⏱ Auto-shutdown in {remaining} seconds</p>
  </div>
  <script>
    var remaining = {remaining};
    var alive = true;
    function shutdown() {{
      if (!alive) return;
      alive = false;
      var card = document.getElementById('card');
      card.innerHTML = '<h1>◈ Cognithor</h1><p class="sub" style="color:#f0883e;margin-top:1rem;">⏱ Server has shut down</p><p class="info">The QR server has stopped. Re-run the command to start a new one.</p>';
    }}
    function updateTimer() {{
      var t = document.getElementById('timer');
      if (!t || !alive) return;
      remaining--;
      if (remaining <= 0) {{
        shutdown();
      }} else {{
        t.textContent = '⏱ Auto-shutdown in ' + remaining + ' seconds';
      }}
    }}
    setInterval(updateTimer, 1000);
    function heartbeat() {{
      if (!alive) return;
      fetch('{page_path}').then(function(r) {{
        if (!r.ok) shutdown();
      }}).catch(function() {{
        shutdown();
      }});
    }}
    setInterval(heartbeat, 2000);
  </script>
</body>
</html>"""

    class QRHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?", 1)[0].rstrip("/") or "/"
            if path == qr_path:
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(qr_bytes)
            elif path == page_path:
                remaining = max(0, int(deadline - time.time()))
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(_make_html(remaining).encode())
            else:
                # No credential material on any unauthenticated path.
                self.send_response(404)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()

        def log_message(self, fmt, *args):
            pass

    server = HTTPServer(("0.0.0.0", port), QRHandler)
    server.timeout = 0.5
    deadline = time.time() + 60

    def _make_qr_panel(remaining: int) -> Panel:
        text = Text.assemble(
            ("\n", ""),
            (f"    Open http://{primary_host}:{port}{page_path} in your browser\n", ""),
            ("" if not lan_ip else f"    Or http://localhost:{port}{page_path}\n"),
            ("\n", ""),
            ("    Scan the QR code from the webpage to connect your frontend\n", "dim"),
            ("\n", ""),
            (f"    [ Auto-shutdown in {remaining}s ]", "bold yellow"),
            ("\n", ""),
        )
        return Panel(
            text,
            title="[bold cyan]QR Code Server[/bold cyan]",
            subtitle="[dim]Ctrl+C to stop early[/dim]",
            box=rich_box.ROUNDED,
            border_style="cyan",
            padding=(1, 3),
        )

    try:
        with Live(_make_qr_panel(60), console=console, refresh_per_second=4, transient=True) as live:
            while time.time() < deadline:
                remaining = max(0, int(deadline - time.time()))
                live.update(_make_qr_panel(remaining))
                try:
                    server.handle_request()
                except KeyboardInterrupt:
                    raise
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

    print_empty()
    print_info("QR server stopped.")


def _copy_to_clipboard(text: str) -> bool:
    try:
        import pyperclip
        pyperclip.copy(text)
        return True
    except Exception as exc:
        logger.warning("pyperclip failed: %s", exc)

    import subprocess
    try:
        if sys.platform == "darwin":
            p = subprocess.Popen(
                ["pbcopy"], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            p.communicate(input=text.encode())
            return p.returncode == 0
        elif sys.platform == "linux":
            p = subprocess.Popen(
                ["xclip", "-selection", "clipboard"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            p.communicate(input=text.encode())
            return p.returncode == 0
    except Exception as exc:
        logger.warning("clipboard subprocess failed: %s", exc)
    return False


def _do_encrypt() -> None:
    if not PYSQLCIPHER_AVAILABLE:
        print_error("pysqlcipher3 is not installed. Cannot encrypt.")
        print_info("Install: pip install pysqlcipher3")
        pause()
        return

    if CONFIG["use_encryption"]:
        print_warning("Databases are already encrypted.")
        pause()
        return

    print_header("Encrypt Database", "plain-text → SQLCipher")
    print_info("This encrypts both databases with a new key.")
    print_info("The key will be stored in your system keyring.")
    print_empty()

    if not confirm("Proceed with encryption?", default=False):
        print_warning("Cancelled.")
        return

    from secure_db_service.encrypt import encrypt_databases

    with spinner("Encrypting") as progress:
        task = progress.add_task("", total=None)
        try:
            encrypt_databases(CONFIG["config_mgr"], CONFIG["tracker"])
            CONFIG["use_encryption"] = True
            progress.stop()
            print_success("Databases are now ENCRYPTED")
            print_info("Restart the server for the change to take effect.")
        except Exception as e:
            progress.stop()
            print_error(f"Encryption failed: {e}")

    pause()


def _do_decrypt() -> None:
    if not CONFIG["use_encryption"]:
        print_warning("Databases are already plain-text.")
        pause()
        return

    print_header("Decrypt Database", "SQLCipher → plain-text")
    print_info("This decrypts both databases to plain-text SQLite.")
    print_empty()

    if not confirm("Proceed with decryption?", default=False):
        print_warning("Cancelled.")
        return

    from secure_db_service.decrypt import decrypt_databases

    with spinner("Decrypting") as progress:
        task = progress.add_task("", total=None)
        try:
            decrypt_databases(CONFIG["config_mgr"], CONFIG["tracker"])
            CONFIG["use_encryption"] = False
            progress.stop()
            print_success("Databases are now plain-text")
            print_info("Restart the server for the change to take effect.")
        except Exception as e:
            progress.stop()
            print_error(f"Decryption failed: {e}")

    pause()


def cmd_database_menu() -> None:
    while True:
        print_empty()
        print_encryption_status_panel(
            encrypted=CONFIG["use_encryption"],
            pysqlcipher_available=PYSQLCIPHER_AVAILABLE,
        )

        if not CONFIG["use_encryption"] and not PYSQLCIPHER_AVAILABLE:
            print_empty()
            console.print(Panel(
                Text(
                    "pysqlcipher3 is required to enable encryption.\n\n"
                    "  sudo apt install libsqlcipher-dev\n"
                    "  pip install pysqlcipher3",
                    style="yellow",
                ),
                title="[bold yellow]Encryption unavailable[/bold yellow]",
                box=rich_box.HEAVY,
                border_style="yellow",
                padding=(1, 2),
            ))
        elif not CONFIG["use_encryption"] and PYSQLCIPHER_AVAILABLE:
            print_empty()
            print_hint("Databases are plain-text. Encrypt them to protect data at rest.")

        print_empty()

        if CONFIG["use_encryption"]:
            choices = ["Decrypt database (SQLCipher → plain-text)", "Back to main menu"]
            default = 1
        else:
            choices = ["Encrypt database (plain-text → SQLCipher)", "Back to main menu"]
            default = 1

        choice = choose(
            choices,
            title="Select an action",
            default=default,
            hint="Manage database encryption",
        )

        if choice == 1:
            return

        if CONFIG["use_encryption"]:
            _do_decrypt()
        else:
            _do_encrypt()


def cmd_time_menu() -> None:
    time_svc = CONFIG.get("time_svc")
    if time_svc is None:
        print_warning("Time service not initialized.")
        pause()
        return

    while True:
        print_header("Time Configuration", "Main > Time")

        cfg = time_svc.get_config()
        now = time_svc.now()

        lines = [
            f"  Real epoch:    {cfg.real_epoch}",
            f"  Agent epoch:   {cfg.agent_epoch}",
            f"  Ratio:         {cfg.ratio}x",
            "",
            f"  Current agent time: {now.strftime('%Y-%m-%d %H:%M:%S UTC')}",
            f"  Current timestamp:  {time_svc.now_timestamp():.0f}",
        ]
        now_real = __import__('datetime').datetime.now(__import__('datetime').timezone.utc)
        lines.append(f"  Real time:          {now_real.strftime('%Y-%m-%d %H:%M:%S UTC')}")

        console.print(Panel(
            Text("\n".join(lines)),
            title="[bold cyan]Time Configuration[/bold cyan]",
            box=rich_box.ROUNDED,
            border_style="cyan",
            padding=(1, 2),
        ))

        print_empty()
        choice = choose(
            [
                "Set real epoch (day one mapping)",
                "Set agent epoch (day one mapping)",
                "Set ratio (speed multiplier)",
                "Reset to defaults (1970-01-01 1:1)",
                "Back to main menu",
            ],
            title="Select an action",
            default=4,
            hint="Time flows at ratio × real time from real_epoch",
        )

        if choice == 4:
            return

        if choice == 0:
            val = ask(
                "Real epoch (ISO datetime)",
                default=cfg.real_epoch,
                hint="e.g. 1999-05-21T00:00:00+00:00",
            )
            if val:
                try:
                    time_svc.set_config(real_epoch=str(val))
                    for _a in (CONFIG.get("agent_mgr").list_agents()
                               if CONFIG.get("agent_mgr") else []):
                        _cli_record(_a.agent_id, "__time__", "clock_set",
                                    "Simulated clock changed via operator console",
                                    extra={"type": "time"})
                    print_success("Real epoch updated")
                except Exception as e:
                    print_error(str(e))

        elif choice == 1:
            val = ask(
                "Agent epoch (ISO datetime)",
                default=cfg.agent_epoch,
                hint="e.g. 2024-06-15T00:00:00+00:00",
            )
            if val:
                try:
                    time_svc.set_config(agent_epoch=str(val))
                    for _a in (CONFIG.get("agent_mgr").list_agents()
                               if CONFIG.get("agent_mgr") else []):
                        _cli_record(_a.agent_id, "__time__", "clock_set",
                                    "Simulated clock changed via operator console",
                                    extra={"type": "time"})
                    print_success("Agent epoch updated")
                except Exception as e:
                    print_error(str(e))

        elif choice == 2:
            val = ask(
                "Ratio (speed multiplier)",
                default=str(cfg.ratio),
                hint="1.0 = real time, 3.0 = 3x faster, 0.5 = half speed",
            )
            if val:
                try:
                    time_svc.set_config(ratio=float(val))
                    for _a in (CONFIG.get("agent_mgr").list_agents()
                               if CONFIG.get("agent_mgr") else []):
                        _cli_record(_a.agent_id, "__time__", "clock_set",
                                    "Simulated clock changed via operator console",
                                    extra={"type": "time"})
                    print_success(f"Ratio set to {float(val)}x")
                except (ValueError, Exception) as e:
                    print_error(str(e))

        elif choice == 3:
            if confirm("Reset time config to defaults (1970-01-01, 1:1)?"):
                from core.time.time_service import _DEFAULT_REAL_EPOCH, _DEFAULT_AGENT_EPOCH, _DEFAULT_RATIO
                time_svc.set_config(
                    real_epoch=_DEFAULT_REAL_EPOCH,
                    agent_epoch=_DEFAULT_AGENT_EPOCH,
                    ratio=_DEFAULT_RATIO,
                )
                for _a in (CONFIG.get("agent_mgr").list_agents()
                           if CONFIG.get("agent_mgr") else []):
                    _cli_record(_a.agent_id, "__time__", "clock_set",
                                "Simulated clock reset via operator console",
                                extra={"type": "time"})
                print_success("Reset to defaults")


def interactive_main() -> bool:
    print_banner(subtitle="Backend Management CLI")
    console.print(
        Text("Manage providers, models, encryption, and connection info", style="dim"),
        justify="center",
    )

    try:
        if db_exists():
            use_enc = detect_db_encryption()
            _init_services(use_enc)
            enc_label = "ENCRYPTED" if use_enc else "plain-text"
            print_success(f"Database loaded ({enc_label})")
            print_hint("All services initialized and ready")
        else:
            print_warning("No database found. Let's set one up.")
            print_hint("You'll be guided through initialization")
            print_empty()
            use_enc = confirm("Enable database encryption?", default=PYSQLCIPHER_AVAILABLE)
            cmd_init(use_encryption=use_enc, verbose=False)
            _init_services(use_encryption=use_enc)
    except Exception as e:
        print_error(str(e))
        import traceback
        traceback.print_exc()
        sys.exit(1)

    try:
        while True:

            if CONFIG["use_encryption"]:
                enc_label = "ENCRYPTED"
            elif PYSQLCIPHER_AVAILABLE:
                enc_label = "plain-text"
            else:
                enc_label = "plain-text !"

            config_mgr = CONFIG.get("config_mgr")
            tracker = CONFIG.get("tracker")
            agent_mgr = CONFIG.get("agent_mgr")
            app_registry = CONFIG.get("app_registry")
            status_api = "N/A"
            status_providers = "0"
            status_agents = "0"
            status_apps = "0"
            status_active = "none"
            if config_mgr and tracker:
                try:
                    cfg = config_mgr.get_all_config()
                    status_api = f"{cfg.get('api_host', '0.0.0.0')}:{cfg.get('api_port', '4464')}"
                    providers = tracker.list_providers()
                    status_providers = str(len(providers))
                    if agent_mgr:
                        status_agents = str(len(agent_mgr.list_agents()))
                    if app_registry:
                        status_apps = str(len(app_registry.list_apps()))
                    act = [p.name for p in providers if any(p.active_models.values()) or p.is_active]
                    status_active = act[0] if act else "none"
                except Exception:
                    pass

            status_lines = Text.assemble(
                ("\n", ""),
                (f"  {'Database:':<13}", "bold"), (f"{DB_PATH}\n", "cyan"),
                (f"  {'Encryption:':<13}", "bold"), (f"{enc_label}\n", "cyan"),
                (f"  {'API:':<13}", "bold"), (f"{status_api}\n", "cyan"),
                (f"  {'Providers:':<13}", "bold"), (f"{status_providers}", "cyan"),
                ("  active: ", "dim"), (f"{status_active}\n", "cyan"),
                (f"  {'Agents:':<13}", "bold"), (f"{status_agents}", "cyan"),
                (f"  {'Apps:':<13}", "bold"), (f"{status_apps}\n", "cyan"),
            )

            console.print(Panel(
                status_lines,
                title="[bold cyan]Main Menu[/bold cyan]",
                subtitle="[dim]navigate with ↑↓ · Enter to select[/dim]",
                box=rich_box.ROUNDED,
                border_style="cyan",
                padding=(1, 3),
            ))

            choice = choose(
                [
                    "Get started (guided setup)",
                    "Provider Management",
                    "Agent Management",
                    "App Management",
                    "Time Configuration",
                    "Database Management",
                    "Connection Info",
                    "Start server",
                    "Quit",
                ],
                title="Select an option",
                default=0 if status_agents == "0" else 7,
                hint="Manage Cognithor backend configuration",
            )

            if choice == 0:
                if cmd_get_started():
                    return True
            elif choice == 1:
                cmd_providers_menu()
            elif choice == 2:
                if cmd_agents_menu():
                    return True
            elif choice == 3:
                cmd_apps_menu()
            elif choice == 4:
                cmd_time_menu()
            elif choice == 5:
                cmd_database_menu()
            elif choice == 6:
                cmd_connection_info()
            elif choice == 7:
                return True
            elif choice == 8:
                print_empty()
                console.print(
                    Panel(
                        Text("Thanks for using Cognithor!", style="bold cyan"),
                        box=rich_box.HEAVY,
                        border_style="cyan",
                        padding=(1, 4),
                    )
                )
                return False
    except KeyboardInterrupt:
        print_empty()
        console.print(
            Panel(
                Text("Thanks for using Cognithor!", style="bold cyan"),
                box=rich_box.HEAVY,
                border_style="cyan",
                padding=(1, 4),
            )
        )
        return False
