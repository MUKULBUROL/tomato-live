"""The order state machine.

Legal transitions only, and one place that knows them, so an illegal move is a
409 instead of a corrupted order.

    PLACED -> ACCEPTED -> READY -> PICKED_UP -> DELIVERED
    PLACED/ACCEPTED -> CANCELLED (customer, restaurant, admin)
    READY/PICKED_UP -> CANCELLED (admin only, so a rider is never stranded)
"""
from __future__ import annotations

from fastapi import HTTPException

STATES = ["PLACED", "ACCEPTED", "READY", "PICKED_UP", "DELIVERED", "CANCELLED"]

TRANSITIONS: dict[str, set[str]] = {
    "PLACED": {"ACCEPTED", "CANCELLED"},
    "ACCEPTED": {"READY", "CANCELLED"},
    "READY": {"PICKED_UP", "CANCELLED"},
    "PICKED_UP": {"DELIVERED", "CANCELLED"},
    "DELIVERED": set(),
    "CANCELLED": set(),
}

# who may perform each transition
ACTORS: dict[tuple[str, str], set[str]] = {
    ("PLACED", "ACCEPTED"): {"restaurant", "admin"},
    ("ACCEPTED", "READY"): {"restaurant", "admin"},
    ("READY", "PICKED_UP"): {"rider", "admin"},
    ("PICKED_UP", "DELIVERED"): {"rider", "admin"},
    ("PLACED", "CANCELLED"): {"customer", "restaurant", "admin"},
    ("ACCEPTED", "CANCELLED"): {"customer", "restaurant", "admin"},
}


def check(current: str, target: str, role: str) -> None:
    if target not in STATES:
        raise HTTPException(status_code=422, detail=f"unknown status: {target}")
    if target not in TRANSITIONS.get(current, set()):
        raise HTTPException(
            status_code=409,
            detail=f"illegal transition {current} -> {target}",
        )
    allowed = ACTORS.get((current, target), {"admin"})
    if role not in allowed:
        raise HTTPException(
            status_code=403,
            detail=f"role {role} cannot move {current} -> {target}",
        )
