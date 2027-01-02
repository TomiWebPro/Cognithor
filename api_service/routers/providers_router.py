from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request, status
from starlette.concurrency import run_in_threadpool
from endpoint import EndpointManager, ProviderRecord, chatgpt_plan, claude_code
from endpoint.local_services import (
    SERVICES,
    find_local_services,
    local_provider,
    provider_of,
)
from endpoint.model_catalog import change_models, provider_offer
from endpoint.provider_sync import sync_provider_models
from endpoint.providers import DEFAULT_BODY_TEMPLATE, validate_provider_target

from ..auth import get_current_user, require_admin

router = APIRouter(tags=["providers"])

# Issue #153: provider api_key values are live secrets. Redact them from every
# response like settings secrets (same frozen-core exception as #108).
REDACTED = "***redacted***"

# Issues #209/#282: headers_template / body_template are merged verbatim into
# every outbound request, so they are live credentials too. Redact values
# whose header name looks secret-bearing; body_template is an opaque string
# that may embed any secret, so it is redacted wholesale.
_SENSITIVE_HEADER_RE = re.compile(
    r"authoriz|api[-_]?key|token|secret|password|credential",
    re.IGNORECASE,
)

# Issue #307: error strings echo full request URLs (httpx includes the URL,
# often carrying ?api_key=... in the query). Redact sensitive query values.
_SENSITIVE_QUERY_RE = re.compile(
    r"([?&;](?:api[-_]?key|token|key|secret|password|auth)[^=]*=)([^&\s\"']+)",
    re.IGNORECASE,
)


def sanitize_provider_error(message: str) -> str:
    """Strip embedded credentials from an error string before returning it."""
    if not isinstance(message, str):
        message = str(message)
    return _SENSITIVE_QUERY_RE.sub(r"\1" + REDACTED, message)


def _redact_provider(record) -> dict:
    data = dict(vars(record))
    if data.get("api_key"):
        data["api_key"] = REDACTED
    headers = data.get("headers_template")
    if isinstance(headers, dict) and headers:
        data["headers_template"] = {
            name: (REDACTED if _SENSITIVE_HEADER_RE.search(str(name)) else value)
            for name, value in headers.items()
        }
    if data.get("body_template"):
        data["body_template"] = REDACTED
    return data


def _get_endpoint_mgr(request: Request) -> EndpointManager:
    return request.app.state.endpoint_mgr


@router.get("/providers")
async def list_providers(
    endpoint_mgr: EndpointManager = Depends(_get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    providers = endpoint_mgr.tracker.list_providers()
    return [_redact_provider(p) for p in providers]


@router.get("/providers/{name}")
async def get_provider(
    name: str,
    endpoint_mgr: EndpointManager = Depends(_get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    record = endpoint_mgr.tracker.get_provider(name)
    if record is None:
        raise HTTPException(status_code=404, detail="Provider not found")
    return _redact_provider(record)


@router.post("/providers", dependencies=[Depends(require_admin)])
async def create_provider(
    payload: dict,
    endpoint_mgr: EndpointManager = Depends(_get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    name = payload.get("name")
    if not name:
        raise HTTPException(status_code=422, detail="Field 'name' is required")
    api_key = payload.get("api_key")
    if api_key == REDACTED:
        api_key = None
    # Issue #183: refuse to store a hostile record — an absolute
    # endpoint_path overriding base_url, or a blocked-literal target, must
    # fail here rather than at chat/test time.
    try:
        validate_provider_target(
            payload.get("base_url", ""),
            payload.get("endpoint_path", "/chat/completions"),
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    record = ProviderRecord(
        name=name,
        api_key=api_key,
        base_url=payload.get("base_url", ""),
        endpoint_path=payload.get("endpoint_path", "/chat/completions"),
        models=payload.get("models", {}),
        active_models=payload.get("active_models", {}),
        model_pricing=payload.get("model_pricing", {}),
        model_routes=payload.get("model_routes", {}),
        headers_template=payload.get("headers_template", {}),
        auth_type=payload.get("auth_type", "bearer"),
        auth_header_name=payload.get("auth_header_name"),
        body_template=payload.get("body_template") or DEFAULT_BODY_TEMPLATE,
        response_content_path=payload.get("response_content_path", "choices.0.message.content"),
        response_usage_input_path=payload.get("response_usage_input_path", "usage.prompt_tokens"),
        response_usage_output_path=payload.get("response_usage_output_path", "usage.completion_tokens"),
        response_usage_cost_path=payload.get("response_usage_cost_path"),
        is_streaming=payload.get("is_streaming", False),
        is_active=payload.get("is_active", False),
        max_retries=payload.get("max_retries", 3),
        timeout_seconds=payload.get("timeout_seconds", 60),
        max_concurrent=payload.get("max_concurrent", 5),
    )
    endpoint_mgr.register_provider(record)
    return _redact_provider(record)


@router.put("/providers/{name}", dependencies=[Depends(require_admin)])
async def update_provider(
    name: str,
    payload: dict,
    endpoint_mgr: EndpointManager = Depends(_get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    existing = endpoint_mgr.tracker.get_provider(name)
    if existing is None:
        raise HTTPException(status_code=404, detail="Provider not found")
    # A redacted echo (or omission) keeps the stored key; only a fresh value
    # rotates it. This also means the key can no longer be *cleared* to null
    # via PUT — an acceptable trade for killing redacted-echo clobbering.
    incoming_key = payload.get("api_key", existing.api_key)
    if incoming_key in (None, "", REDACTED):
        incoming_key = existing.api_key
    # Issue #183: same store-time guard as create_provider.
    try:
        validate_provider_target(
            payload.get("base_url", existing.base_url),
            payload.get("endpoint_path", existing.endpoint_path),
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    record = ProviderRecord(
        id=existing.id,
        name=name,
        api_key=incoming_key,
        base_url=payload.get("base_url", existing.base_url),
        endpoint_path=payload.get("endpoint_path", existing.endpoint_path),
        models=payload.get("models", existing.models),
        active_models=payload.get("active_models", existing.active_models),
        model_pricing=payload.get("model_pricing", existing.model_pricing),
        model_routes=payload.get("model_routes", existing.model_routes),
        headers_template=payload.get("headers_template", existing.headers_template),
        auth_type=payload.get("auth_type", existing.auth_type),
        auth_header_name=payload.get("auth_header_name", existing.auth_header_name),
        body_template=(
            payload.get("body_template")
            or existing.body_template
            or DEFAULT_BODY_TEMPLATE
        ),
        response_content_path=payload.get("response_content_path", existing.response_content_path),
        response_usage_input_path=payload.get("response_usage_input_path", existing.response_usage_input_path),
        response_usage_output_path=payload.get("response_usage_output_path", existing.response_usage_output_path),
        response_usage_cost_path=payload.get("response_usage_cost_path", existing.response_usage_cost_path),
        is_streaming=payload.get("is_streaming", existing.is_streaming),
        is_active=payload.get("is_active", existing.is_active),
        max_retries=payload.get("max_retries", existing.max_retries),
        timeout_seconds=payload.get("timeout_seconds", existing.timeout_seconds),
        max_concurrent=payload.get("max_concurrent", existing.max_concurrent),
    )
    endpoint_mgr.register_provider(record)
    return _redact_provider(record)


@router.delete("/providers/{name}", dependencies=[Depends(require_admin)])
async def delete_provider(
    name: str,
    endpoint_mgr: EndpointManager = Depends(_get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    if not endpoint_mgr.delete_provider(name):
        raise HTTPException(status_code=404, detail="Provider not found")
    return {"deleted": True}


@router.post("/providers/{name}/sync", dependencies=[Depends(require_admin)])
async def sync_provider(
    name: str,
    payload: dict | None = None,
    endpoint_mgr: EndpointManager = Depends(_get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    """Fetch the provider's live model catalog + pricing and persist it.

    Optional body: ``api_key`` (override) and ``mode``: ``full`` (default,
    replace model selection with the whole catalog) or ``existing`` (keep the
    current model selection, refresh pricing/routes for those models only).
    """
    existing = endpoint_mgr.tracker.get_provider(name)
    if existing is None:
        raise HTTPException(status_code=404, detail="Provider not found")
    payload = payload or {}
    incoming_key = payload.get("api_key")
    if incoming_key in (None, "", REDACTED):
        incoming_key = None
    mode = "existing" if str(payload.get("mode") or "").lower() == "existing" else "full"

    def _run():
        summary = sync_provider_models(existing, api_key=incoming_key, mode=mode)
        endpoint_mgr.register_provider(existing)
        return summary

    try:
        summary = await run_in_threadpool(_run)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=sanitize_provider_error(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=sanitize_provider_error(e))
    return {"provider": _redact_provider(existing), **summary}


def _model_ids(payload: dict, key: str) -> list[str]:
    ids = payload.get(key) or []
    if not isinstance(ids, list) or not all(isinstance(i, str) and i for i in ids):
        raise HTTPException(status_code=422, detail=f"Field '{key}' must be a list of model names")
    return list(dict.fromkeys(ids))


async def _outside(work):
    """Runs work that asks a provider, in a thread, with readable errors."""
    try:
        return await run_in_threadpool(work)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=sanitize_provider_error(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=sanitize_provider_error(e))


@router.get("/providers/{name}/catalog", dependencies=[Depends(require_admin)])
async def provider_catalog(
    name: str,
    endpoint_mgr: EndpointManager = Depends(_get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    """Every model the provider offers, described; nothing is stored."""
    existing = endpoint_mgr.tracker.get_provider(name)
    if existing is None:
        raise HTTPException(status_code=404, detail="Provider not found")
    return await _outside(
        lambda: provider_offer(existing, plan=endpoint_mgr.plan_models(existing))
    )


@router.post("/providers/{name}/models", dependencies=[Depends(require_admin)])
async def change_provider_models(
    name: str,
    payload: dict,
    endpoint_mgr: EndpointManager = Depends(_get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    """Add and remove single models: ``{"add": [...], "remove": [...]}``."""
    add, remove = _model_ids(payload, "add"), _model_ids(payload, "remove")
    if endpoint_mgr.tracker.get_provider(name) is None:
        raise HTTPException(status_code=404, detail="Provider not found")

    def _run():
        record = endpoint_mgr.tracker.get_provider(name)
        plan = endpoint_mgr.plan_models(record) if add else None
        changed = change_models(record, add, remove, plan=plan)
        endpoint_mgr.register_provider(record)
        return {"provider": _redact_provider(record), **changed}

    return await _outside(_run)


@router.get("/plans", dependencies=[Depends(require_admin)])
async def plans(
    endpoint_mgr: EndpointManager = Depends(_get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    """The subscriptions agents can use, and how far each one is set up."""
    def _run():
        def name(auth_type):
            record = endpoint_mgr.plan_provider(auth_type)
            return record.name if record else None

        return {
            "chatgpt": {
                **endpoint_mgr.chatgpt.status(), "provider": name(chatgpt_plan.AUTH_TYPE),
            },
            "claude_code": {
                **claude_code.status(), "provider": name(claude_code.AUTH_TYPE),
            },
        }

    return await _outside(_run)


@router.post("/plans/claude-code/connect", dependencies=[Depends(require_admin)])
async def connect_claude_code(
    endpoint_mgr: EndpointManager = Depends(_get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    """Let agents answer through the Claude Code the user is signed in to."""
    def _run():
        now = claude_code.status()
        if not now["installed"]:
            raise ValueError("Claude Code is not installed on this computer")
        if not now["signed_in"]:
            raise ValueError("Sign in to Claude Code first: run 'claude auth login'")
        return _redact_provider(endpoint_mgr.add_plan(claude_code.provider_record()))

    return await _outside(_run)


@router.post("/plans/chatgpt/sign-in", dependencies=[Depends(require_admin)])
async def chatgpt_plan_sign_in(
    payload: dict,
    endpoint_mgr: EndpointManager = Depends(_get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    """Opens OpenAI's page in a browser on the computer Cognithor runs on."""
    def _run():
        plan = endpoint_mgr.chatgpt
        page = plan.start(other_account=payload.get("other_account") is True)
        return {**page, "opened": plan.open_page(page["url"])}

    return await _outside(_run)


@router.post("/plans/chatgpt/sign-out", dependencies=[Depends(require_admin)])
async def chatgpt_plan_sign_out(
    endpoint_mgr: EndpointManager = Depends(_get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    return await _outside(endpoint_mgr.chatgpt.sign_out)


@router.get("/local-services", dependencies=[Depends(require_admin)])
async def local_services(
    endpoint_mgr: EndpointManager = Depends(_get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    """Model servers that answer on this computer right now."""
    return await run_in_threadpool(
        lambda: find_local_services(endpoint_mgr.tracker.list_providers())
    )


@router.post("/local-services/{service_id}/connect", dependencies=[Depends(require_admin)])
async def connect_local_service(
    service_id: str,
    endpoint_mgr: EndpointManager = Depends(_get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    """Make a local service a provider, or add the models it has got since."""
    if service_id not in SERVICES:
        raise HTTPException(status_code=404, detail="Unknown local service")

    def _run():
        fresh = local_provider(service_id)
        record = provider_of(service_id, endpoint_mgr.tracker.list_providers())
        if record is None:
            if endpoint_mgr.tracker.get_provider(service_id) is not None:
                raise ValueError(f"Another provider is already called '{service_id}'")
            record = fresh
        for model_id in fresh.models:
            record.models.setdefault(model_id, model_id)
            record.model_pricing.setdefault(model_id, fresh.model_pricing[model_id])
        endpoint_mgr.register_provider(record)
        return _redact_provider(record)

    return await _outside(_run)


@router.post("/providers/{name}/test", dependencies=[Depends(require_admin)])
async def test_provider(
    name: str,
    payload: dict,
    endpoint_mgr: EndpointManager = Depends(_get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    existing = endpoint_mgr.tracker.get_provider(name)
    if existing is None:
        raise HTTPException(status_code=404, detail="Provider not found")

    model_name = payload.get("model")
    if model_name:
        try:
            # Issue #458: blocking provider I/O runs in a worker thread.
            result = await run_in_threadpool(endpoint_mgr.test_model, name, model_name)
            if result.get("error"):
                result["error"] = sanitize_provider_error(result["error"])
            return {"provider": name, "model": model_name, **result}
        except ValueError as e:
            raise HTTPException(status_code=400, detail=sanitize_provider_error(e))
        except Exception as e:
            return {"provider": name, "model": model_name, "available": False, "latency_ms": None, "error": sanitize_provider_error(e), "last_checked": None}

    try:
        # Issue #458: blocking provider I/O runs in a worker thread.
        status_result = await run_in_threadpool(endpoint_mgr.check_status, name)
        error = status_result.error
        return {
            "provider": name,
            "available": status_result.available,
            "latency_ms": status_result.latency_ms,
            "error": sanitize_provider_error(error) if error else None,
            "last_checked": status_result.last_checked,
        }
    except Exception as e:
        return {
            "provider": name,
            "available": False,
            "latency_ms": None,
            "error": sanitize_provider_error(e),
            "last_checked": None,
        }


@router.post("/providers/{name}/test-model/{model}", dependencies=[Depends(require_admin)])
async def test_model(
    name: str,
    model: str,
    endpoint_mgr: EndpointManager = Depends(_get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    existing = endpoint_mgr.tracker.get_provider(name)
    if existing is None:
        raise HTTPException(status_code=404, detail="Provider not found")
    try:
        # Issue #458: blocking provider I/O runs in a worker thread.
        result = await run_in_threadpool(endpoint_mgr.test_model, name, model)
        if result.get("error"):
            result["error"] = sanitize_provider_error(result["error"])
        return {"provider": name, "model": model, **result}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=sanitize_provider_error(e))
    except Exception as e:
        return {"provider": name, "model": model, "available": False, "latency_ms": None, "error": sanitize_provider_error(e), "last_checked": None}
