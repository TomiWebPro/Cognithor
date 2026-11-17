from __future__ import annotations

import base64
import io
import json

import qrcode
from fastapi import APIRouter, Depends
from fastapi.responses import Response

from ..auth import get_current_user
from ..dependencies import get_config_mgr
from ..database import ApiConfigManager

router = APIRouter(tags=["onboarding"])


def _get_passkey_data(config_mgr: ApiConfigManager) -> dict:
    config = config_mgr.get_all_config()
    host = config.get("api_host", "0.0.0.0")
    port = config.get("api_port", "8000")
    encryption_available = config_mgr._svc._cipher_available

    row = config_mgr._svc.query_one(
        "SELECT username FROM api_users ORDER BY id LIMIT 1"
    )
    username = row["username"] if row else "admin"
    password = config_mgr.get_config("frontend_password") or "admin"

    return {
        "host": host,
        "port": int(port),
        "username": username,
        "password": password,
        "encryption_available": encryption_available,
    }


def _encode_passkey(data: dict) -> str:
    return base64.urlsafe_b64encode(
        json.dumps(data, separators=(",", ":")).encode()
    ).decode()


def _generate_qr(text: str) -> bytes:
    qr = qrcode.make(text)
    buf = io.BytesIO()
    qr.save(buf, format="PNG")
    return buf.getvalue()


@router.get("/onboarding/passkey")
async def get_onboarding_passkey(
    _: str = Depends(get_current_user),
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
):
    data = _get_passkey_data(config_mgr)
    passkey = _encode_passkey(data)
    qr_bytes = _generate_qr(passkey)
    return {
        "passkey": passkey,
        "qr_code": base64.b64encode(qr_bytes).decode(),
    }


@router.get("/onboarding/passkey.qr", response_class=Response)
async def get_onboarding_passkey_qr(
    _: str = Depends(get_current_user),
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
):
    data = _get_passkey_data(config_mgr)
    passkey = _encode_passkey(data)
    qr_bytes = _generate_qr(passkey)
    return Response(content=qr_bytes, media_type="image/png")
