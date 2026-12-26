"""Tomato Live: order dispatch and live tracking backend.

Endpoints (kept exactly as the brief names them):
  POST /api/orders                          create, Idempotency-Key required
  POST /api/orders/{id}/status              move the state machine
  GET  /api/orders/{id}                     read one order
  GET  /api/orders/{id}/track               SSE stream: status, rider, ETA
  POST /api/riders/{id}/location            location ping
  GET  /api/riders/{id}/offers              pending offers for a rider
  POST /api/riders/{id}/offers/{offer}/accept
  POST /api/payments/webhook                signed provider webhook
  POST /api/support/ask                     grounded support answers
  POST /api/support/classify-delay          ops delay classification
  POST /api/eval/actors                     test actors, EVAL_MODE only
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db, payments, support
from .config import settings
from .dispatch import dispatcher
from .events import hub
from .geo import haversine_m, rider_index
from .ratelimit import FixedWindow, client_key
from .security import current_user, issue_token, require
from .state_machine import STATES, check as check_transition


login_limiter = FixedWindow(limit=settings.login_per_min)
webhook_limiter = FixedWindow(limit=settings.webhook_per_min)


def _rebuild_rider_index() -> None:
    rider_index.clear()
    rows = db.query(
        "SELECT id, lat, lng, last_ping FROM riders"
        " WHERE lat IS NOT NULL AND lng IS NOT NULL AND last_ping IS NOT NULL"
    )
    for row in rows:
        rider_index.upsert(row["id"], float(row["lat"]), float(row["lng"]), float(row["last_ping"]))


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.connect()
    _rebuild_rider_index()
    await dispatcher.start()
    try:
        yield
    finally:
        await dispatcher.stop()


app = FastAPI(title="Tomato Live", version="1.0.0", lifespan=lifespan,
              description="Order dispatch and live tracking backend for the India AI Open Round 2 brief.")


# ---- schemas -------------------------------------------------------------
class LatLng(BaseModel):
    lat: float = Field(..., ge=-90, le=90)
    lng: float = Field(..., ge=-180, le=180)


class LoginRequest(BaseModel):
    role: str
    name: str | None = None
    phone: str | None = None
    lat: float = Field(default=12.9716, ge=-90, le=90)
    lng: float = Field(default=77.5946, ge=-180, le=180)


class CreateOrderRequest(BaseModel):
    restaurant_id: str
    total: float = Field(..., gt=0)
    drop: LatLng


class StatusUpdateRequest(BaseModel):
    status: str
    note: str | None = None


class SupportAskRequest(BaseModel):
    order_id: str
    question: str = "where is my order?"


class SupportClassifyRequest(BaseModel):
    order_id: str


class EvalActorsRequest(BaseModel):
    riders: int = Field(default=0, ge=0)
    restaurants: int = Field(default=0, ge=0)
    customers: int = Field(default=0, ge=0)
    near: LatLng = Field(default_factory=lambda: LatLng(lat=12.9716, lng=77.5946))
    rider_capacity: int = Field(default=settings.default_rider_capacity, ge=1)


# ---- helpers -------------------------------------------------------------
def order_json(row) -> dict:
    return {
        "id": row["id"],
        "status": row["status"],
        "total": row["total"],
        "currency": row["currency"],
        "customer_id": row["customer_id"],
        "restaurant_id": row["restaurant_id"],
        "rider_id": row["rider_id"],
        "payment_status": row["payment_status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "delay_reason": row["delay_reason"],
        "pickup": {"lat": row["pickup_lat"], "lng": row["pickup_lng"]},
        "drop": {"lat": row["drop_lat"], "lng": row["drop_lng"]},
    }


def fetch_order(order_id: str):
    row = db.one("SELECT * FROM orders WHERE id = ?", (order_id,))
    if row is None:
        raise HTTPException(status_code=404, detail="order not found")
    return row


def authorise_order(row, user: dict) -> None:
    role = user.get("role")
    if role == "admin":
        return
    if role == "customer" and row["customer_id"] == user["sub"]:
        return
    if role == "restaurant" and row["restaurant_id"] == user.get("restaurant_id"):
        return
    if role == "rider" and row["rider_id"] == user.get("rider_id"):
        return
    raise HTTPException(status_code=403, detail="not your order")


def log_event(order_id: str, status: str, actor: str, note: str | None = None) -> None:
    db.execute(
        "INSERT INTO order_events (order_id, status, actor, note, at) VALUES (?, ?, ?, ?, ?)",
        (order_id, status, actor, note, db.now()),
    )


def eta_seconds(order_id: str) -> dict | None:
    order = db.one("SELECT * FROM orders WHERE id = ?", (order_id,))
    if order is None or not order["rider_id"]:
        return None
    position = rider_index.position(order["rider_id"])
    if position is None:
        return None
    lat, lng, at = position
    if order["status"] in {"PICKED_UP"}:
        target = (order["drop_lat"], order["drop_lng"])
    else:
        target = (order["pickup_lat"], order["pickup_lng"])
    if target[0] is None or target[1] is None:
        return None
    distance = haversine_m(lat, lng, target[0], target[1])
    travel = distance / settings.rider_speed_mps
    if order["status"] == "READY":
        travel += 120  # rider still has to reach the restaurant and collect it
    return {
        "type": "eta",
        "order_id": order_id,
        "status": order["status"],
        "rider_id": order["rider_id"],
        "rider": {"lat": lat, "lng": lng, "ping_age_s": round(time.time() - at, 1)},
        "distance_m": round(distance, 1),
        "eta_seconds": int(travel),
        "eta_at": round(time.time() + travel, 1),
    }


# ---- auth ----------------------------------------------------------------
@app.post("/api/auth/login")
def login(payload: LoginRequest, request: Request):
    """Dev login. In production this is the phone OTP flow; here it mints a
    role token so the testers and the walkthrough have a way in."""
    login_limiter.check(client_key(request))
    role = payload.role
    if role not in {"customer", "restaurant", "rider", "admin"}:
        raise HTTPException(status_code=422, detail="role must be customer, restaurant, rider or admin")
    user_id = db.new_id("usr")
    name = payload.name or f"{role.title()}"
    db.execute(
        "INSERT INTO users (id, role, name, phone, created_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, role, name, payload.phone, db.now()),
    )
    extra: dict = {}
    if role == "restaurant":
        restaurant_id = db.new_id("res")
        lat = float(payload.lat)
        lng = float(payload.lng)
        db.execute(
            "INSERT INTO restaurants (id, user_id, name, lat, lng) VALUES (?, ?, ?, ?, ?)",
            (restaurant_id, user_id, name, lat, lng),
        )
        extra["restaurant_id"] = restaurant_id
    if role == "rider":
        rider_id = db.new_id("rid")
        db.execute(
            "INSERT INTO riders (id, user_id, name, capacity, status) VALUES (?, ?, ?, ?, 'offline')",
            (rider_id, user_id, name, settings.default_rider_capacity),
        )
        extra["rider_id"] = rider_id
    token = issue_token(user_id, role, extra)
    return {"token": token, "user_id": user_id, "role": role, **extra}


# ---- orders --------------------------------------------------------------
@app.post("/api/orders", status_code=201)
def create_order(
    payload: CreateOrderRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict = Depends(require("customer")),
):
    if not idempotency_key:
        raise HTTPException(status_code=400, detail="Idempotency-Key header is required")

    existing = db.one(
        "SELECT * FROM orders WHERE customer_id = ? AND idempotency_key = ?",
        (user["sub"], idempotency_key),
    )
    if existing:
        return JSONResponse(status_code=200, content={**order_json(existing), "duplicate": True})

    restaurant = db.one("SELECT * FROM restaurants WHERE id = ?", (payload.restaurant_id,))
    if restaurant is None:
        raise HTTPException(status_code=422, detail="unknown restaurant_id")
    total = payload.total
    drop_lat, drop_lng = float(payload.drop.lat), float(payload.drop.lng)

    order_id = db.new_id("ord")
    now = db.now()
    try:
        db.execute(
            "INSERT INTO orders (id, customer_id, restaurant_id, status, payment_status, total,"
            " idempotency_key, pickup_lat, pickup_lng, drop_lat, drop_lng, created_at, updated_at)"
            " VALUES (?, ?, ?, 'PLACED', 'pending', ?, ?, ?, ?, ?, ?, ?, ?)",
            (order_id, user["sub"], restaurant["id"], float(total), idempotency_key,
             restaurant["lat"], restaurant["lng"], drop_lat, drop_lng, now, now),
        )
    except Exception:
        # two requests raced on the same key: the loser returns the winner
        existing = db.one(
            "SELECT * FROM orders WHERE customer_id = ? AND idempotency_key = ?",
            (user["sub"], idempotency_key),
        )
        if existing:
            return JSONResponse(status_code=200, content={**order_json(existing), "duplicate": True})
        raise
    log_event(order_id, "PLACED", user["sub"])
    dispatcher.publish_order(order_id, "status", status="PLACED")
    return order_json(fetch_order(order_id))


@app.get("/api/orders")
def list_orders(user: dict = Depends(current_user), limit: int = 100):
    """What the console reads. Scoped by role: admin sees the city, everyone
    else sees their own slice."""
    role = user.get("role")
    if role == "admin":
        rows = db.query("SELECT * FROM orders ORDER BY created_at DESC LIMIT ?", (limit,))
    elif role == "restaurant":
        rows = db.query("SELECT * FROM orders WHERE restaurant_id = ? ORDER BY created_at DESC LIMIT ?",
                        (user.get("restaurant_id"), limit))
    elif role == "rider":
        rows = db.query("SELECT * FROM orders WHERE rider_id = ? ORDER BY created_at DESC LIMIT ?",
                        (user.get("rider_id"), limit))
    else:
        rows = db.query("SELECT * FROM orders WHERE customer_id = ? ORDER BY created_at DESC LIMIT ?",
                        (user["sub"], limit))
    return {"orders": [order_json(row) for row in rows]}


@app.get("/api/riders")
def list_riders(user: dict = Depends(current_user)):
    if user.get("role") not in {"admin", "restaurant"}:
        if user.get("role") == "rider":
            rows = db.query("SELECT * FROM riders WHERE id = ?", (user.get("rider_id"),))
        else:
            raise HTTPException(status_code=403, detail="requires role: admin, restaurant or rider")
    else:
        rows = db.query("SELECT * FROM riders ORDER BY name ASC")
    now = time.time()
    out = []
    for row in rows:
        position = rider_index.position(row["id"])
        active = db.one(
            "SELECT COUNT(*) AS n FROM orders WHERE rider_id = ? AND status IN ('READY','PICKED_UP')",
            (row["id"],),
        )["n"]
        out.append({
            "id": row["id"],
            "name": row["name"],
            "capacity": row["capacity"],
            "active_orders": active,
            "lat": position[0] if position else row["lat"],
            "lng": position[1] if position else row["lng"],
            "ping_age_s": round(now - (row["last_ping"] or 0), 1) if row["last_ping"] else None,
            "status": "online" if row["last_ping"] and now - row["last_ping"] <= settings.rider_offline_after_s else "offline",
        })
    return {"riders": out}


@app.get("/api/orders/{order_id}/events")
def get_order_events(order_id: str, user: dict = Depends(current_user)):
    row = fetch_order(order_id)
    authorise_order(row, user)
    rows = db.query("SELECT status, actor, note, at FROM order_events WHERE order_id = ? ORDER BY at ASC",
                    (order_id,))
    return {"order_id": order_id, "events": [
        {"status": r["status"], "actor": r["actor"], "note": r["note"], "at": r["at"]} for r in rows
    ]}


@app.get("/api/orders/{order_id}")
def get_order(order_id: str, user: dict = Depends(current_user)):
    row = fetch_order(order_id)
    authorise_order(row, user)
    return order_json(row)


@app.post("/api/orders/{order_id}/status")
def set_status(order_id: str, payload: StatusUpdateRequest, user: dict = Depends(current_user)):
    row = fetch_order(order_id)
    authorise_order(row, user)
    target = (payload.status or "").upper()
    check_transition(row["status"], target, user.get("role"))
    if target == "ACCEPTED" and row["payment_status"] != "succeeded":
        raise HTTPException(status_code=409, detail="payment has not succeeded yet")

    db.execute("UPDATE orders SET status = ?, updated_at = ? WHERE id = ?",
               (target, db.now(), order_id))
    log_event(order_id, target, user["sub"], payload.note)
    updated = fetch_order(order_id)
    dispatcher.publish_order(order_id, "status", status=target)
    if target == "READY":
        dispatcher.enqueue(order_id)
    return order_json(updated)


# ---- riders --------------------------------------------------------------
@app.post("/api/riders/{rider_id}/location")
def post_location(rider_id: str, payload: LatLng, user: dict = Depends(current_user)):
    if user.get("role") not in {"rider", "admin"}:
        raise HTTPException(status_code=403, detail="riders only")
    if user.get("role") == "rider" and user.get("rider_id") != rider_id:
        raise HTTPException(status_code=403, detail="not your rider id")
    rider = db.one("SELECT * FROM riders WHERE id = ?", (rider_id,))
    if rider is None:
        raise HTTPException(status_code=404, detail="rider not found")
    lat, lng = float(payload.lat), float(payload.lng)

    now = time.time()
    db.execute("UPDATE riders SET lat = ?, lng = ?, last_ping = ?, status = 'available' WHERE id = ?",
               (lat, lng, now, rider_id))
    db.execute("INSERT INTO location_pings (rider_id, lat, lng, at) VALUES (?, ?, ?, ?)",
               (rider_id, lat, lng, now))
    rider_index.upsert(rider_id, lat, lng, now)

    # push the new position to anyone tracking an order this rider is carrying
    rows = db.query(
        "SELECT id FROM orders WHERE rider_id = ? AND status IN ('READY','PICKED_UP')", (rider_id,)
    )
    for row in rows:
        tick = eta_seconds(row["id"])
        if tick:
            hub.publish(f"order:{row['id']}", tick)
    return {"rider_id": rider_id, "lat": lat, "lng": lng, "at": now, "status": "available"}


@app.get("/api/riders/{rider_id}/offers")
def rider_offers(rider_id: str, user: dict = Depends(current_user)):
    if user.get("role") not in {"rider", "admin"}:
        raise HTTPException(status_code=403, detail="riders only")
    if user.get("role") == "rider" and user.get("rider_id") != rider_id:
        raise HTTPException(status_code=403, detail="not your rider id")
    now = time.time()
    rows = db.query(
        "SELECT id, order_id FROM offers WHERE rider_id = ? AND status = 'pending' AND expires_at >= ?"
        " ORDER BY created_at ASC",
        (rider_id, now),
    )
    return {"offers": [{"offer_id": row["id"], "order_id": row["order_id"]} for row in rows]}


@app.post("/api/riders/{rider_id}/offers/{offer_id}/accept")
def accept_offer(rider_id: str, offer_id: str, user: dict = Depends(current_user)):
    if user.get("role") not in {"rider", "admin"}:
        raise HTTPException(status_code=403, detail="riders only")
    if user.get("role") == "rider" and user.get("rider_id") != rider_id:
        raise HTTPException(status_code=403, detail="not your rider id")
    try:
        order = dispatcher.accept_offer(rider_id, offer_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except TimeoutError:
        raise HTTPException(status_code=409, detail="offer_expired")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"offer_id": offer_id, "order_id": order["id"], "status": order["status"],
            "rider_id": rider_id, "accepted": True}


# ---- tracking ------------------------------------------------------------
@app.get("/api/orders/{order_id}/track")
async def track(order_id: str, user: dict = Depends(current_user)):
    row = fetch_order(order_id)
    authorise_order(row, user)
    channel = f"order:{order_id}"

    async def stream():
        queue = hub.subscribe(channel)
        opened_at = time.time()
        try:
            yield f"event: snapshot\ndata: {json.dumps(order_json(fetch_order(order_id)))}\n\n"
            tick = eta_seconds(order_id)
            if tick:
                yield f"event: eta\ndata: {json.dumps(tick)}\n\n"
            while True:
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=2.0)
                    kind = json.loads(payload).get("type", "update")
                    yield f"event: {kind}\ndata: {payload}\n\n"
                except asyncio.TimeoutError:
                    pass
                tick = eta_seconds(order_id)
                if tick:
                    yield f"event: eta\ndata: {json.dumps(tick)}\n\n"
                if time.time() - opened_at > settings.sse_idle_close_s:
                    yield f"event: closed\ndata: {json.dumps({'status': 'idle_timeout'})}\n\n"
                    break
                current = db.one("SELECT status FROM orders WHERE id = ?", (order_id,))
                if current is None or current["status"] in {"DELIVERED", "CANCELLED"}:
                    yield f"event: closed\ndata: {json.dumps({'status': current['status'] if current else 'gone'})}\n\n"
                    break
        finally:
            hub.unsubscribe(channel, queue)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---- payments ------------------------------------------------------------
@app.post("/api/payments/webhook")
async def payment_webhook(request: Request):
    webhook_limiter.check(client_key(request))
    raw = await request.body()
    signature = request.headers.get("X-Signature", "")
    result = payments.handle(raw, signature)
    if result.get("order_id"):
        dispatcher.publish_order(result["order_id"], "payment", payment_status="succeeded")
    return result


# ---- support -------------------------------------------------------------
@app.post("/api/support/ask")
def support_ask(payload: SupportAskRequest, user: dict = Depends(current_user)):
    order_id = payload.order_id
    question = payload.question or "where is my order?"
    row = db.one("SELECT * FROM orders WHERE id = ?", (order_id,))
    if row is not None:
        authorise_order(row, user)
    return support.answer(order_id, question)


@app.post("/api/support/classify-delay")
def support_classify(payload: SupportClassifyRequest, user: dict = Depends(current_user)):
    order_id = payload.order_id
    row = db.one("SELECT * FROM orders WHERE id = ?", (order_id,))
    if row is not None:
        authorise_order(row, user)
    result = support.classify_delay(order_id)
    if result.get("found") and result.get("reason"):
        db.execute("UPDATE orders SET delay_reason = ?, updated_at = ? WHERE id = ?",
                   (result["reason"], db.now(), order_id))
    return result


# ---- eval hooks ----------------------------------------------------------
@app.post("/api/eval/actors")
def eval_actors(payload: EvalActorsRequest):
    if not settings.eval_mode:
        raise HTTPException(status_code=404, detail="not found")
    lat = float(payload.near.lat)
    lng = float(payload.near.lng)
    capacity = int(payload.rider_capacity)
    riders, restaurants, customers = [], [], []

    for index in range(int(payload.riders)):
        user_id, rider_id = db.new_id("usr"), db.new_id("rid")
        db.execute("INSERT INTO users (id, role, name, created_at) VALUES (?, 'rider', ?, ?)",
                   (user_id, f"rider-{index}", db.now()))
        db.execute("INSERT INTO riders (id, user_id, name, capacity, lat, lng, last_ping, status)"
                   " VALUES (?, ?, ?, ?, ?, ?, ?, 'available')",
                   (rider_id, user_id, f"rider-{index}", capacity, lat, lng, time.time()))
        rider_index.upsert(rider_id, lat, lng, time.time())
        riders.append({"id": rider_id, "token": issue_token(user_id, "rider", {"rider_id": rider_id}),
                       "capacity": capacity})

    for index in range(int(payload.restaurants)):
        user_id, restaurant_id = db.new_id("usr"), db.new_id("res")
        db.execute("INSERT INTO users (id, role, name, created_at) VALUES (?, 'restaurant', ?, ?)",
                   (user_id, f"restaurant-{index}", db.now()))
        db.execute("INSERT INTO restaurants (id, user_id, name, lat, lng) VALUES (?, ?, ?, ?, ?)",
                   (restaurant_id, user_id, f"restaurant-{index}", lat, lng))
        restaurants.append({"id": restaurant_id,
                            "token": issue_token(user_id, "restaurant", {"restaurant_id": restaurant_id})})

    for index in range(int(payload.customers)):
        user_id = db.new_id("usr")
        db.execute("INSERT INTO users (id, role, name, created_at) VALUES (?, 'customer', ?, ?)",
                   (user_id, f"customer-{index}", db.now()))
        customers.append({"id": user_id, "token": issue_token(user_id, "customer")})

    return {"riders": riders, "restaurants": restaurants, "customers": customers,
            "near": {"lat": lat, "lng": lng}, "rider_capacity": capacity}


@app.post("/api/eval/reset")
def eval_reset():
    if not settings.eval_mode:
        raise HTTPException(status_code=404, detail="not found")
    db.reset()
    rider_index.clear()
    return {"reset": True}


# ---- ops -----------------------------------------------------------------
@app.get("/healthz")
def healthz():
    return {
        "status": "ok",
        "eval_mode": settings.eval_mode,
        "riders_indexed": rider_index.size(),
        "offer_timeout_s": settings.offer_timeout_s,
        "radius_m": settings.dispatch_radius_m,
        "queue": dispatcher.queue.qsize(),
    }


@app.get("/api", response_class=JSONResponse)
def api_index():
    """Machine-readable summary; the console itself is served from web/ at /."""
    return {
        "service": "Tomato Live",
        "docs": "/docs",
        "health": "/healthz",
        "console": "/",
        "endpoints": [
            "POST /api/orders",
            "GET /api/orders",
            "GET /api/orders/{id}",
            "POST /api/orders/{id}/status",
            "GET /api/orders/{id}/events",
            "GET /api/orders/{id}/track",
            "GET /api/riders",
            "POST /api/riders/{id}/location",
            "GET /api/riders/{id}/offers",
            "POST /api/riders/{id}/offers/{offer_id}/accept",
            "POST /api/payments/webhook",
            "POST /api/support/ask",
            "POST /api/support/classify-delay",
            "POST /api/eval/actors",
            "POST /api/eval/reset",
        ],
    }


@app.exception_handler(HTTPException)
async def error_shape(request: Request, exc: HTTPException):
    """One error format everywhere: {"error": {"code", "message"}}."""
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.status_code, "message": exc.detail}},
        headers=getattr(exc, "headers", None),
    )


@app.exception_handler(RequestValidationError)
async def validation_error_shape(request: Request, exc: RequestValidationError):
    """Keep Pydantic validation failures in the same error envelope."""
    first = exc.errors()[0] if exc.errors() else {}
    loc = ".".join(str(p) for p in first.get("loc", ()) if p != "body")
    msg = first.get("msg", "validation error")
    detail = f"{loc}: {msg}" if loc else msg
    return JSONResponse(
        status_code=422,
        content={"error": {"code": 422, "message": detail}},
    )


# The console. Mounted last so every API route above wins; html=True serves
# index.html at /.
_web_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
if os.path.isdir(_web_dir):
    app.mount("/", StaticFiles(directory=_web_dir, html=True), name="web")
