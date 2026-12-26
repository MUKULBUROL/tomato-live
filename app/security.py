"""JWT auth with roles. HS256, hand rolled so the service has no auth dependency.

Roles: customer, restaurant, rider, admin. Every request carries a bearer
token; the role decides which endpoints are reachable.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
import uuid

from fastapi import Depends, Header, HTTPException, Query

from .config import settings

ROLES = {"customer", "restaurant", "rider", "admin"}


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def issue_token(subject: str, role: str, extra: dict | None = None) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": subject,
        "role": role,
        "iat": int(time.time()),
        "exp": int(time.time()) + settings.jwt_ttl_s,
        "jti": uuid.uuid4().hex,
    }
    if extra:
        payload.update(extra)
    signing_input = f"{_b64(json.dumps(header, separators=(',', ':')).encode())}." \
                    f"{_b64(json.dumps(payload, separators=(',', ':')).encode())}"
    signature = hmac.new(settings.jwt_secret.encode(), signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{_b64(signature)}"


def decode_token(token: str) -> dict:
    try:
        header_b64, payload_b64, signature_b64 = token.split(".")
    except ValueError:
        raise HTTPException(status_code=401, detail="malformed token")
    signing_input = f"{header_b64}.{payload_b64}"
    try:
        raw_sig = _unb64(signature_b64)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=401, detail="malformed token signature")
    expected = hmac.new(settings.jwt_secret.encode(), signing_input.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(expected, raw_sig):
        raise HTTPException(status_code=401, detail="bad signature")
    try:
        payload = json.loads(_unb64(payload_b64))
    except (binascii.Error, ValueError, UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=401, detail="malformed token payload")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=401, detail="malformed token payload")
    if payload.get("exp", 0) < time.time():
        raise HTTPException(status_code=401, detail="token expired")
    return payload


async def current_user(
    authorization: str | None = Header(default=None),
    token: str | None = Query(default=None),
) -> dict:
    """Bearer header, or ?token= for the SSE stream where headers are awkward."""
    raw = None
    if authorization and authorization.lower().startswith("bearer "):
        raw = authorization.split(" ", 1)[1].strip()
    elif token:
        raw = token
    if not raw:
        raise HTTPException(status_code=401, detail="missing token")
    return decode_token(raw)


def require(*roles: str):
    async def guard(user: dict = Depends(current_user)) -> dict:
        if user.get("role") not in roles and user.get("role") != "admin":
            raise HTTPException(status_code=403, detail=f"requires role: {', '.join(roles)}")
        return user

    return guard
