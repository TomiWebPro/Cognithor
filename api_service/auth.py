from __future__ import annotations

from starlette.concurrency import run_in_threadpool

import math
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt

from agents_service import AgentManager, AgentRecord

from .database import ApiConfigManager

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token")

# Issue #198: the two settings writers shared no policy. The TTL bounds live
# here next to the reader so both routes validate against one definition.
MIN_TOKEN_TTL = 0.5
MAX_TOKEN_TTL = 10.0

# Issue #198: only JOSE HMAC algorithms we actually support. Anything else is
# rejected at the settings boundary before it can brick jwt.decode for all
# subsequent requests.
SUPPORTED_ALGORITHMS = frozenset({"HS256", "HS384", "HS512"})


def get_secret_key(config_mgr: ApiConfigManager) -> str:
    key = config_mgr.get_config("secret_key")
    if not key:
        raise RuntimeError("secret_key not configured in database")
    return key


def get_algorithm(config_mgr: ApiConfigManager) -> str:
    alg = config_mgr.get_config("algorithm")
    return alg or "HS256"


def get_expire_minutes(config_mgr: ApiConfigManager) -> float:
    val = config_mgr.get_config("access_token_expire_minutes")
    try:
        result = float(val) if val else 10.0
    except (ValueError, TypeError):
        return 10.0
    # Issue #456 defense in depth: a poisoned non-finite row (written before
    # the boundary validators below existed) must not lock out all logins.
    if not math.isfinite(result) or result <= 0:
        return 10.0
    return result


def parse_token_ttl(raw: object) -> float:
    """Validate a caller-supplied TTL (issues #198/#456).

    Returns the finite float minutes. Raises ``ValueError`` for non-numeric,
    non-finite (NaN/inf — NaN compares false against every bound) or
    out-of-range values so both settings writers share one policy.
    """
    ttl = float(raw)  # may raise ValueError/TypeError
    if not math.isfinite(ttl) or ttl < MIN_TOKEN_TTL or ttl > MAX_TOKEN_TTL:
        raise ValueError(
            f"Token expiry must be between {MIN_TOKEN_TTL} and {MAX_TOKEN_TTL} minutes"
        )
    return ttl


def create_access_token(
    data: dict,
    config_mgr: ApiConfigManager,
    expires_delta: timedelta | None = None,
    token_version: int | None = None,
) -> str:
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(
            minutes=get_expire_minutes(config_mgr)
        )
    to_encode.update({"exp": expire})
    if token_version is not None:
        to_encode["ver"] = token_version
    secret = get_secret_key(config_mgr)
    algorithm = get_algorithm(config_mgr)
    return jwt.encode(to_encode, secret, algorithm=algorithm)


def authenticate_user(
    config_mgr: ApiConfigManager,
    username: str,
    password: str,
) -> bool:
    return config_mgr.verify_user(username, password)


def _get_config_mgr(request: Request) -> ApiConfigManager:
    return request.app.state.config_mgr


async def get_current_user(
    request: Request,
    token: str = Depends(oauth2_scheme),
    config_mgr: ApiConfigManager = Depends(_get_config_mgr),
) -> str:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    superseded_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Token superseded by another login",
        headers={"WWW-Authenticate": "Bearer"},
    )

    auth_token = getattr(request.state, "auth_token", None)
    if auth_token:
        token = auth_token

    def validate_token():
        try:
            secret = get_secret_key(config_mgr)
            algorithm = get_algorithm(config_mgr)
            payload = jwt.decode(token, secret, algorithms=[algorithm])
            username = payload.get("sub")
            if username is None:
                raise credentials_exception
        except JWTError:
            raise credentials_exception

        if not config_mgr.user_exists(username):
            raise credentials_exception

        token_ver = payload.get("ver")
        # Issue #290: the claim is required, not optional. Both legitimate issuers
        # always embed ``ver``; a signed token without it can only come from a
        # leaked signing key, and the old ``is not None`` short-circuit made such
        # a token permanently unrevocable. Any mismatch — missing or stale — is a
        # superseded token.
        current_ver = config_mgr.get_token_version(username)
        if token_ver != current_ver:
            raise superseded_exception

        return username

    return await run_in_threadpool(validate_token)


async def require_admin(
    current_user: str = Depends(get_current_user),
    config_mgr: ApiConfigManager = Depends(_get_config_mgr),
) -> str:
    """Issue #339: global gateway mutations are operator/admin only.

    The seeded ``admin`` account is the single administrator; accounts created
    through ``POST /settings/users`` are ordinary users and cannot repoint,
    delete or test shared providers.
    """
    if not await run_in_threadpool(config_mgr.is_admin, current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator privileges required",
        )
    return current_user


def require_agent_owner(
    agent_mgr: AgentManager,
    agent_id: str,
    current_user: str,
    config_mgr: ApiConfigManager,
) -> AgentRecord:
    """Issue #214: return ``agent_id`` only if the caller owns it.

    The single admin/operator keeps access to every agent (including legacy
    rows with no owner), so the existing frontend flow is unchanged. Any other
    user gets the same 404 as an unknown agent, which avoids leaking whether a
    foreign agent exists. Call this before reading or mutating agent state on
    every per-agent route; row-level scoping (#144/#145) still applies too.
    """
    agent = agent_mgr.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    if not config_mgr.is_admin(current_user) and agent.owner != current_user:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


async def require_agent_scope(
    request: Request,
    current_user: str = Depends(get_current_user),
    config_mgr: ApiConfigManager = Depends(_get_config_mgr),
) -> None:
    """Router-level guard for every per-agent route (issue #214).

    Resolves the agent from the route path (``/agents/{agent_id}/...``), the
    ``agent_id`` query parameter used by the bare-id routes, or the owning
    agent of ``/tabs/{tab_id}/...`` and delegates to ``require_agent_owner``.
    Global routes mounted on the same routers carry no agent scope and pass
    through unchanged.
    """
    agent_mgr: AgentManager | None = getattr(request.app.state, "agent_mgr", None)
    if agent_mgr is None:
        return

    agent_id = request.path_params.get("agent_id") or request.query_params.get("agent_id")
    if not agent_id:
        tab_id = request.path_params.get("tab_id")
        if tab_id:
            tab_mgr = getattr(request.app.state, "app_tab_mgr", None)
            tab = await run_in_threadpool(tab_mgr.get_open_app, tab_id) if tab_mgr is not None else None
            agent_id = tab.agent_id if tab is not None else None
    if not agent_id:
        return

    await run_in_threadpool(require_agent_owner, agent_mgr, agent_id, current_user, config_mgr)
