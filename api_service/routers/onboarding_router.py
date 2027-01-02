from __future__ import annotations

import base64
import io
import json

import qrcode
from qrcode.image.pure import PyPNGImage
from fastapi import APIRouter, Depends
from fastapi.responses import Response

from ..auth import get_current_user
from ..dependencies import get_config_mgr
from ..database import ApiConfigManager
from ..net import reachable_hosts

router = APIRouter(tags=["onboarding"])


def _get_passkey_data(config_mgr: ApiConfigManager, current_user: str) -> dict:
    config = config_mgr.get_all_config()
    hosts = reachable_hosts(config.get("api_host", "0.0.0.0"))
    port = config.get("api_port", "4464")
    encryption_available = config_mgr._svc._cipher_available

    # Issue #285: the passkey identifies the CALLER's own account and never
    # carries a reusable password. The old code returned the first account's
    # live login password (base64 is an encoding, not protection) to any JWT
    # holder — a full admin credential to whoever asked.
    return {
        "host": hosts[0],
        "hosts": hosts,
        "port": int(port),
        "username": current_user,
        "encryption_available": encryption_available,
    }


def _encode_passkey(data: dict) -> str:
    return base64.urlsafe_b64encode(
        json.dumps(data, separators=(",", ":")).encode()
    ).decode()


def _generate_qr(text: str) -> bytes:
    qr = qrcode.make(text, image_factory=PyPNGImage)
    buf = io.BytesIO()
    qr.save(buf)
    return buf.getvalue()


@router.get("/onboarding/passkey")
async def get_onboarding_passkey(
    current_user: str = Depends(get_current_user),
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
):
    data = _get_passkey_data(config_mgr, current_user)
    passkey = _encode_passkey(data)
    qr_bytes = _generate_qr(passkey)
    return {
        "passkey": passkey,
        "qr_code": base64.b64encode(qr_bytes).decode(),
    }


@router.get("/onboarding/passkey.qr", response_class=Response)
async def get_onboarding_passkey_qr(
    current_user: str = Depends(get_current_user),
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
):
    data = _get_passkey_data(config_mgr, current_user)
    passkey = _encode_passkey(data)
    qr_bytes = _generate_qr(passkey)
    return Response(content=qr_bytes, media_type="image/png")
