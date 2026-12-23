from __future__ import annotations
import hashlib
import os
import secrets
from pathlib import Path
from typing import Optional


SERVICE_NAME = "Cognithor"
KEY_NAME = "db_key"
# Headless installs can supply the at-rest key here even when a caller passes
# key_env_var=None (api_service/log_service/endpoint all do by default).
DEFAULT_KEY_ENV_VAR = "COGNITHOR_DB_KEY"


def _data_dir() -> Path:
    """The install's data dir, resolved like api_service.database.DB_DIR."""
    return Path(os.environ.get("COGNITHOR_DATA_DIR")
                or Path(__file__).resolve().parent.parent / "data"
                ).expanduser().resolve()


def install_key_name(key_name: str = KEY_NAME) -> str:
    """Keyring entry for THIS install: the global name plus a data-dir suffix.

    Every install of the same OS user used to share one ``Cognithor/db_key``
    entry, so one install could read or overwrite another's at-rest key (the
    same isolation gap the bootstrap admin password had before d1526200).
    The suffix is the first 8 hex chars of sha256(DB_DIR), exactly like the
    per-install bootstrap credential file.
    """
    digest = hashlib.sha256(str(_data_dir()).encode()).hexdigest()[:8]
    return f"{key_name}.{digest}"


def _read_names(key_name: str) -> list[str]:
    """Entries to try when reading: this install's first, then the legacy one.

    The legacy global ``db_key`` entry is only consulted for an install that
    already has a database, so a fresh install never adopts another install's
    key - it creates its own suffixed entry. Existing installs keep working.
    """
    if key_name != KEY_NAME:
        return [key_name]
    names = [install_key_name()]
    if (_data_dir() / "cognithor.db").exists():
        names.append(KEY_NAME)
    return names


def _write_name(key_name: str) -> str:
    """Entry to write: the per-install one for the at-rest key."""
    return install_key_name() if key_name == KEY_NAME else key_name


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
    for name in _read_names(key_name):
        try:
            val = keyring.get_password(service_name, name)
        except Exception as e:
            logger.error("Failed to get key '%s/%s': %s", service_name, name, e)
            continue
        if val:
            return val
    return None


def set_key(
    key: str,
    service_name: str = SERVICE_NAME,
    key_name: str = KEY_NAME,
) -> bool:
    if not _keyring_available():
        return False
    import keyring
    name = _write_name(key_name)
    try:
        keyring.set_password(service_name, name, key)
        return True
    except Exception as e:
        logger.error("Failed to set key '%s/%s': %s", service_name, name, e)
        return False


def delete_key(
    service_name: str = SERVICE_NAME,
    key_name: str = KEY_NAME,
) -> bool:
    name = _write_name(key_name)
    if not get_key(service_name, name):
        return True
    if not _keyring_available():
        return False
    import keyring
    try:
        keyring.delete_password(service_name, name)
        return True
    except Exception as e:
        logger.error("Failed to delete key '%s/%s': %s", service_name, name, e)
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
