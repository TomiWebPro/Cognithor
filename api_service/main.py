"""FastAPI application and ASGI entry point for Cognithor."""

from __future__ import annotations

import os
from functools import partial

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api_service.bootstrap import service_lifespan


def create_app(use_encryption: bool | None = None, *, lifespan=None) -> FastAPI:
    """Build the API with automatic DB detection or an explicit encryption mode.

    A supplied lifespan can provide alternative services through app.state.
    """
    from api_service.middleware import EncryptionMiddleware
    from api_service.routers import (
        agents_router,
        alarms_router,
        apps_router,
        auth_router,
        base,
        onboarding_router,
        providers_router,
        security_router,
        settings_router,
        stats_router,
        time_router,
        notes_router,
        diary_router,
    )

    app = FastAPI(
        title="Cognithor API",
        description="REST API for the Cognithor autonomous agent system",
        version="0.1.0",
        lifespan=lifespan if lifespan is not None else partial(
            service_lifespan, use_encryption=use_encryption,
        ),
    )

    app.include_router(base.router)
    app.include_router(auth_router.router)
    app.include_router(alarms_router.router)
    app.include_router(onboarding_router.router)
    app.include_router(security_router.router)
    app.include_router(settings_router.router)
    app.include_router(providers_router.router)
    app.include_router(agents_router.router)
    app.include_router(apps_router.router)
    app.include_router(stats_router.router)
    app.include_router(time_router.router)
    app.include_router(notes_router.router)
    app.include_router(diary_router.router)

    app.add_middleware(EncryptionMiddleware)

    # A web frontend served from another origin needs CORS. Off unless asked
    # for; authentication stays a bearer token, so no cookies are involved.
    origins = [o.strip() for o in os.environ.get("COGNITHOR_CORS_ORIGINS", "").split(",") if o.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware, allow_origins=origins,
            allow_methods=["*"], allow_headers=["*"],
        )

    return app


app = create_app()


def main():
    from cli_service.server import main as server_main
    server_main()


if __name__ == "__main__":
    main()
