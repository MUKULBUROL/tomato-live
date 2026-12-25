"""AI support that cannot invent a status.

The brief asks for an assistant that answers "where is my order" and "why is it
late" from real order data through tool calls. The trick to never inventing a
status is to make the answer a rendering of tool output: every sentence comes
from a tool result, and if the tools return nothing the answer says so.

The tool layer is deterministic on purpose. It is the same tool schema an LLM
would be given, and `answer()` is the only place that decides wording, so an
LLM can be dropped in behind the same interface without changing what the
answer is allowed to claim.
"""
from __future__ import annotations

import time

from . import db
from .config import settings
from .geo import haversine_m, rider_index

STATUS_TEXT = {
    "PLACED": "placed and waiting for the restaurant to accept it",
    "ACCEPTED": "accepted by the restaurant and being prepared",
    "READY": "ready and waiting for a rider",
    "PICKED_UP": "picked up and on the way to you",
    "DELIVERED": "delivered",
    "CANCELLED": "cancelled",
}


# ---- tools ---------------------------------------------------------------
def tool_get_order(order_id: str) -> dict:
    row = db.one("SELECT * FROM orders WHERE id = ?", (order_id,))
    if row is None:
        return {"found": False}
    return {
        "found": True,
        "id": row["id"],
        "status": row["status"],
        "payment_status": row["payment_status"],
        "total": row["total"],
        "rider_id": row["rider_id"],
        "delay_reason": row["delay_reason"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def tool_get_timeline(order_id: str) -> dict:
    rows = db.query(
        "SELECT status, at, note FROM order_events WHERE order_id = ? ORDER BY at ASC", (order_id,)
    )
    return {"events": [{"status": r["status"], "at": r["at"], "note": r["note"]} for r in rows]}


def tool_get_rider_position(order_id: str) -> dict:
    order = db.one("SELECT rider_id, drop_lat, drop_lng, pickup_lat, pickup_lng, status FROM orders WHERE id = ?",
                   (order_id,))
    if order is None or not order["rider_id"]:
        return {"found": False}
    position = rider_index.position(order["rider_id"])
    if position is None:
        return {"found": False, "rider_id": order["rider_id"]}
    lat, lng, at = position
    target_lat = order["drop_lat"] if order["status"] in {"PICKED_UP", "DELIVERED"} else order["pickup_lat"]
    target_lng = order["drop_lng"] if order["status"] in {"PICKED_UP", "DELIVERED"} else order["pickup_lng"]
    distance = None
    if target_lat is not None and target_lng is not None:
        distance = haversine_m(lat, lng, target_lat, target_lng)
    return {
        "found": True,
        "rider_id": order["rider_id"],
        "lat": lat,
        "lng": lng,
        "ping_age_s": round(time.time() - at, 1),
        "distance_m": round(distance, 1) if distance is not None else None,
    }


TOOLS = {
    "get_order": tool_get_order,
    "get_timeline": tool_get_timeline,
    "get_rider_position": tool_get_rider_position,
}


# ---- answer composition --------------------------------------------------
def answer(order_id: str, question: str) -> dict:
    question_l = (question or "").lower()
    order = TOOLS["get_order"](order_id)
    used = ["get_order"]

    if not order["found"]:
        return {
            "answer": "I cannot find an order with that id, so I will not guess at its status.",
            "tools_used": used,
            "grounded": False,
        }

    parts: list[str] = []
    status = order["status"]
    parts.append(f"Order {order_id} is {STATUS_TEXT.get(status, status.lower())}.")

    if status == "READY" and not order["rider_id"]:
        parts.append("No rider has accepted it yet, so I am still looking for one nearby.")
    if order["payment_status"] != "succeeded" and status == "PLACED":
        parts.append("Payment has not been confirmed yet.")

    if "late" in question_l or "delay" in question_l or "why" in question_l:
        timeline = TOOLS["get_timeline"](order_id)
        used.append("get_timeline")
        reason = order.get("delay_reason")
        if reason == "no_rider_available":
            parts.append("It is late because no rider was available nearby when it became ready.")
        elif reason:
            parts.append(f"It is late for this reason: {reason.replace('_', ' ')}.")
        elif timeline["events"]:
            last = timeline["events"][-1]
            waited = int(time.time() - last["at"])
            parts.append(f"The last status change was {waited} seconds ago, at {last['status'].lower()}.")
        else:
            parts.append("There is no delay recorded against it.")

    if status in {"READY", "PICKED_UP"} and order["rider_id"]:
        rider = TOOLS["get_rider_position"](order_id)
        used.append("get_rider_position")
        if rider["found"] and rider.get("distance_m") is not None:
            eta_s = rider["distance_m"] / settings.rider_speed_mps
            parts.append(
                f"A rider is {int(rider['distance_m'])} metres away, about {max(1, int(eta_s // 60))} minutes."
            )
        elif rider["found"]:
            parts.append("A rider is assigned but has not sent a location yet.")
        else:
            parts.append("A rider is assigned but is not reporting a location right now.")

    if status == "DELIVERED":
        parts.append("It has been delivered.")

    return {"answer": " ".join(parts), "tools_used": used, "grounded": True}


def classify_delay(order_id: str) -> dict:
    """Ops view: name the delay from evidence, never from a guess."""
    order = TOOLS["get_order"](order_id)
    if not order["found"]:
        return {"found": False}
    if order["delay_reason"]:
        return {"found": True, "reason": order["delay_reason"], "source": "recorded"}
    timeline = TOOLS["get_timeline"](order_id)["events"]
    if not timeline:
        return {"found": True, "reason": "no_events", "source": "timeline"}
    if order["status"] == "READY" and not order["rider_id"]:
        return {"found": True, "reason": "no_rider_available", "source": "status"}
    last_gap = time.time() - timeline[-1]["at"]
    if last_gap > 600:
        return {"found": True, "reason": "stalled_at_" + timeline[-1]["status"].lower(), "source": "timeline"}
    return {"found": True, "reason": "on_time", "source": "timeline"}
