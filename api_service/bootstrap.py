"""Default runtime services for the API lifespan."""

from __future__ import annotations

import logging
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

PROJECT_ROOT = Path(__file__).resolve().parent.parent
logger = logging.getLogger(__name__)


@asynccontextmanager
async def service_lifespan(app: FastAPI, use_encryption: bool | None):
    from agents_service import AgentManager
    from apps_service import AppRegistry, AgentAppManager
    from core import (
        AlarmScheduler, AlarmService, AppTabManager, DiaryHandler, DiaryService,
        ListAppsHandler, NotesCommandHandler, NotesManager, NoteTabHandler,
        PastActionsHandler, PastActionsService, TimeHandler, TimeService,
    )
    from core.context_window import ContextWindowHandler
    from endpoint import EndpointManager
    from api_service.database import ApiConfigManager
    from log_service import DbLogHandler

    if use_encryption is None:
        from cli_service.server import detect_db_encryption

        use_encryption = detect_db_encryption()

    with ExitStack() as cleanup:
        config_mgr = ApiConfigManager(use_encryption=use_encryption, key_name="db_key")
        app.state.config_mgr = config_mgr
        with config_mgr._svc.request_connection():
            app.state.endpoint_mgr = EndpointManager(svc=config_mgr._svc)
            cleanup.callback(app.state.endpoint_mgr.close)

            app.state.agent_mgr = AgentManager(svc=config_mgr._svc)

            app_registry = AppRegistry(svc=config_mgr._svc)
            apps_dir = PROJECT_ROOT / "apps"
            app_registry.scan_apps_directory(str(apps_dir))
            app.state.app_registry = app_registry
            app.state.agent_app_mgr = AgentAppManager(svc=config_mgr._svc)

            app.state.past_actions_svc = PastActionsService(svc=config_mgr._svc)

            notes_manager = NotesManager(svc=config_mgr._svc)
            app.state.notes_manager = notes_manager

            app_tab_mgr = AppTabManager(
                svc=config_mgr._svc,
                app_registry=app_registry,
                agent_app_mgr=app.state.agent_app_mgr,
            )
            app_tab_mgr.register_handler(
                "__list_apps__", ListAppsHandler(app_registry, app.state.agent_app_mgr),
            )
            app_tab_mgr.register_handler(
                "__past_actions__", PastActionsHandler(app.state.past_actions_svc),
            )
            app_tab_mgr.register_handler("__context_window__", ContextWindowHandler())
            app_tab_mgr.register_handler("__notes__", NotesCommandHandler())
            app_tab_mgr.register_handler("__note__", NoteTabHandler(notes_manager))
            app_tab_mgr.scan_app_handlers(str(apps_dir), lazy=True)
            app.state.app_tab_mgr = app_tab_mgr

            app.state.diary_svc = DiaryService(svc=config_mgr._svc)
            app.state.time_svc = TimeService(svc=config_mgr._svc)
            app.state.alarm_svc = AlarmService(svc=config_mgr._svc, time_svc=app.state.time_svc)

            # Issue #340: bounded in-process record of recent agent runs so the REST
            # endpoints can report status/results for runs executed in a worker.
            from api_service.agent_runs import (
                AgentRunRegistry, RunRecordStore, run_alarm_wake)
            from api_service.alarm_wake import AlarmWakeQueue, AlarmWakeWorker
            # Q09: durable run records - a run killed with the process is
            # marked "interrupted" at startup instead of vanishing.
            run_store = RunRecordStore(config_mgr._svc)
            interrupted = run_store.mark_interrupted()
            if interrupted:
                logger.warning(
                    "Marked %d in-flight run(s) as interrupted after restart",
                    interrupted)
            app.state.agent_run_registry = AgentRunRegistry(store=run_store)

            # Issue #342: due alarms enqueue exactly one bounded wake run into a
            # durable outbox; one worker executes it through the shared runner.
            wake_queue = AlarmWakeQueue(svc=config_mgr._svc)
            wake_worker = AlarmWakeWorker(
                wake_queue, lambda item: run_alarm_wake(app.state, item))
            app.state.alarm_wake_queue = wake_queue
            app.state.alarm_wake_worker = wake_worker

            def _enqueue_wake(alarm: dict) -> None:
                if wake_queue.enqueue(alarm):
                    wake_worker.notify()

            app.state.alarm_scheduler = AlarmScheduler(
                svc=config_mgr._svc,
                time_svc=app.state.time_svc,
                agent_mgr=app.state.agent_mgr,
                on_alarm=_enqueue_wake,
                past_actions_svc=app.state.past_actions_svc,
            )
            app_tab_mgr.register_handler(
                "__diary__", DiaryHandler(app.state.diary_svc, app.state.time_svc),
            )
            app_tab_mgr.register_handler(
                "__time__", TimeHandler(app.state.time_svc, app.state.alarm_svc),
            )

        app.state.encryption_in_progress = False

        degraded = []
        if config_mgr._svc.is_degraded():
            degraded.append(("ApiConfig", config_mgr._svc.degraded_reason))
        if app.state.endpoint_mgr.tracker._svc.is_degraded():
            degraded.append(("Tracker", app.state.endpoint_mgr.tracker._svc.degraded_reason))
        if degraded:
            reasons = ", ".join(f"{name}: {reason}" for name, reason in degraded)
            raise RuntimeError(f"Database startup failed: {reasons}")

        log_handler = DbLogHandler(app.state.endpoint_mgr.log)
        root_logger = logging.getLogger()
        root_logger.addHandler(log_handler)
        cleanup.callback(log_handler.close)
        cleanup.callback(root_logger.removeHandler, log_handler)

        cleanup.callback(wake_worker.stop)
        wake_worker.start()
        cleanup.callback(app.state.alarm_scheduler.stop)
        app.state.alarm_scheduler.start()
        yield
