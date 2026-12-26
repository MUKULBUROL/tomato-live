"""Mock payment provider webhook.

The provider signs `t=<unix seconds>,v1=<hex hmac sha256 of "<t>.<raw body>">`.
Two failures matter and both are tested: a forged signature, and a replayed
event id. A replay is acknowledged but not processed twice, because payment
events are at-least-once by nature.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time

from fastapi import HTTPException

from . import db
from .config import settings

TOLERANCE_S = 300


def parse_signature(header: str) -> tuple[int, str]:
    parts = {}
    for chunk in (header or "").split(","):
        if "=" in chunk:
            key, value = chunk.split("=", 1)
            parts[key.strip()] = value.strip()
    if "t" not in parts or "v1" not in parts:
        raise HTTPException(status_code=400, detail="malformed X-Signature")
    try:
        return int(parts["t"]), parts["v1"]
    except ValueError:
        raise HTTPException(status_code=400, detail="malformed X-Signature")


def verify(raw_body: bytes, header: str, secret: str | None = None) -> int:
    timestamp, provided = parse_signature(header)
    secret = secret or settings.webhook_secret
    expected = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + raw_body, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, provided):
        raise HTTPException(status_code=401, detail="invalid signature")
    if abs(time.time() - timestamp) > TOLERANCE_S:
        raise HTTPException(status_code=401, detail="signature timestamp outside tolerance")
    return timestamp


def handle(raw_body: bytes, signature: str) -> dict:
    verify(raw_body, signature)
    try:
        event = json.loads(raw_body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="body is not JSON")

    event_id = event.get("id")
    if not event_id:
        raise HTTPException(status_code=422, detail="event id is required")

    seen = db.one("SELECT id FROM webhook_events WHERE id = ?", (event_id,))
    if seen:
        return {"status": "duplicate", "id": event_id}

    data = event.get("data") or {}
    order_id = data.get("order_id")
    amount = data.get("amount")
    if amount is not None:
        try:
            amount_val = float(amount)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="invalid payment amount")
        if amount_val < 0:
            raise HTTPException(status_code=422, detail="payment amount must be non-negative")
    else:
        amount_val = None

    with db.transaction() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO webhook_events (id, type, order_id, amount, received_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (event_id, event.get("type"), order_id, amount_val, db.now()),
        )
        if cur.rowcount == 0:
            return {"status": "duplicate", "id": event_id}

        if event.get("type") == "payment.succeeded" and order_id:
            order = conn.execute(
                "SELECT id, status, total FROM orders WHERE id = ?", (order_id,)
            ).fetchone()
            if order is None:
                # a payment for an order we do not know is recorded, not applied
                return {"status": "unknown_order", "id": event_id}
            conn.execute(
                "UPDATE orders SET payment_status = 'succeeded', updated_at = ? WHERE id = ?",
                (db.now(), order_id),
            )
            return {"status": "processed", "id": event_id, "order_id": order_id}

    return {"status": "ignored", "id": event_id, "type": event.get("type")}


def sign(raw_body: bytes, secret: str | None = None, timestamp: int | None = None) -> str:
    """Helper for tests and the simulator: produce the header the provider sends."""
    secret = secret or settings.webhook_secret
    timestamp = timestamp or int(time.time())
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + raw_body, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"
