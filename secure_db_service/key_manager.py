from __future__ import annotations
import os
import secrets
from typing import Optional


SERVICE_NAME = "Cognithor"
KEY_NAME = "db_key"
# Headless installs can supply the at-rest key here even when a caller passes
# key_env_var=None (api_service/log_service/endpoint all do by default).
DEFAULT_KEY_ENV_VAR = "COGNITHOR_DB_KEY"


class NoEncryptionKeyError(RuntimeError):
    """Encryption was requested but no real key is available.

    A published, source-committed key must never be substituted: a DB that
    merely looks encrypted is worse than one that fails closed.
    """


logger = __import__("logging").getLogger(__name__)


def _keyring_available() -> bool:
    try:
        import keyring as _kr

        _kr.get_keyring()
        return True
    except Exception:
        return False


def get_key(
    service_name: str = SERVICE_NAME,
    key_name: str = KEY_NAME,
) -> Optional[str]:
    if not _keyring_available():
        return None
    import keyring
    try:
        val = keyring.get_password(service_name, key_name)
        return val if val else None
    except Exception as e:
        logger.error("Failed to get key '%s/%s': %s", service_name, key_name, e)
        return None


def set_key(
    key: str,
    service_name: str = SERVICE_NAME,
    key_name: str = KEY_NAME,
) -> bool:
    if not _keyring_available():
        return False
    import keyring
    try:
        keyring.set_password(service_name, key_name, key)
        return True
    except Exception as e:
        logger.error("Failed to set key '%s/%s': %s", service_name, key_name, e)
        return False


def delete_key(
    service_name: str = SERVICE_NAME,
    key_name: str = KEY_NAME,
) -> bool:
    if not get_key(service_name, key_name):
        return True
    if not _keyring_available():
        return False
    import keyring
    try:
        keyring.delete_password(service_name, key_name)
        return True
    except Exception as e:
        logger.error("Failed to delete key '%s/%s': %s", service_name, key_name, e)
        return False


def has_key(
    service_name: str = SERVICE_NAME,
    key_name: str = KEY_NAME,
) -> bool:
    return get_key(service_name, key_name) is not None


def get_or_create_key(
    service_name: str = SERVICE_NAME,
    key_name: str = KEY_NAME,
    length: int = 32,
) -> Optional[str]:
    # Operator-supplied secret takes precedence and needs no keyring.
    env_key = os.environ.get(DEFAULT_KEY_ENV_VAR)
    if env_key:
        return env_key
    existing = get_key(service_name, key_name)
    if existing:
        return existing
    new_key = secrets.token_hex(length)
    if set_key(new_key, service_name, key_name):
        return new_key
    logger.error(
        "Could not store encryption key '%s/%s' in keyring and no %s is set; "
        "refusing to substitute a known key.",
        service_name,
        key_name,
        DEFAULT_KEY_ENV_VAR,
    )
    return None


def resolve_key(
    use_encryption: bool,
    service_name: str = SERVICE_NAME,
    key_name: str = KEY_NAME,
    env_var: Optional[str] = None,
) -> Optional[str]:
    if not use_encryption:
        return None

    if env_var:
        val = os.environ.get(env_var)
        if val:
            return val

    # Default headless source, also used when callers pass env_var=None.
    val = os.environ.get(DEFAULT_KEY_ENV_VAR)
    if val:
        return val

    val = get_key(service_name, key_name)
    if val:
        return val

    # Fail closed: never encrypt with a published fallback key.
    return None
