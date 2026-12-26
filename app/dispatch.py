"""Dispatch: hand a ready order to the nearest free rider, safely.

Rules from the brief, and how each is met:

  offer to the nearest available rider in a radius
      candidates come from the in-memory grid, sorted by haversine distance

  accept within 30 seconds or move on
      the worker waits on an asyncio Event with a timeout, then expires the
      offer and tries the next candidate

  never two riders for one order
      one dispatch task per order, and assignment happens under a per-order
      lock with a re-read of the order row, so a late accept cannot overwrite
      an earlier assignment

  never more than capacity for one rider
      a rider's active orders are counted in the same transaction that
      assigns, and the count is checked before an offer is even made

Everything runs inside the event loop, one worker task per order, and nothing
of this happens inside the HTTP request that made the order READY.
"""
from __future__ import annotations

import asyncio
import time

from . import db
from .config import settings
from .events import hub
from .geo import haversine_m, rider_index

ACTIVE_STATES = ("READY", "PICKED_UP")


class Dispatcher:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self._offer_events: dict[str, asyncio.Event] = {}
        self._order_locks: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task] = set()
        self._runner: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.started = False

    # lifecycle -----------------------------------------------------------
    async def start(self) -> None:
        if self.started:
            return
        # A fresh loop per app start: queues, locks and events belong to the
        # loop that made them, so none of them survive a restart.
        self._loop = asyncio.get_running_loop()
        self.queue = asyncio.Queue()
        self._offer_events.clear()
        self._order_locks.clear()
        self.started = True
        self._runner = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self.started = False
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()
        if self._runner:
            self._runner.cancel()
        self._loop = None

    def enqueue(self, order_id: str) -> None:
        # Endpoints run in the threadpool, the worker runs on the event loop:
        # hand the item over on the loop or the worker never wakes up.
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self.queue.put_nowait, order_id)

    async def _run(self) -> None:
        while self.started:
            order_id = await self.queue.get()
            task = asyncio.create_task(self._dispatch(order_id))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    # helpers -------------------------------------------------------------
    def _order_lock(self, order_id: str) -> asyncio.Lock:
        lock = self._order_locks.get(order_id)
        if lock is None:
            lock = asyncio.Lock()
            self._order_locks[order_id] = lock
        return lock

    def active_orders(self, rider_id: str) -> int:
        row = db.one(
            f"SELECT COUNT(*) AS n FROM orders WHERE rider_id = ? AND status IN ({','.join('?' * len(ACTIVE_STATES))})",
            (rider_id, *ACTIVE_STATES),
        )
        return int(row["n"]) if row else 0

    def available_riders(self, lat: float, lng: float, exclude: set[str]) -> list[tuple[str, float]]:
        now = time.time()
        rows = db.query("SELECT id, capacity, last_ping FROM riders")
        # A rider already holding an unexpired offer is not available: without
        # this, every waiting order picks the same nearest rider and 100 offers
        # land on one phone while the rest of the fleet sits idle.
        busy_with_offer = {
            row["rider_id"]
            for row in db.query(
                "SELECT rider_id FROM offers WHERE status = 'pending' AND expires_at >= ?", (now,)
            )
        }
        placeholders = ",".join("?" * len(ACTIVE_STATES))
        active_counts = {
            row["rider_id"]: int(row["n"])
            for row in db.query(
                f"SELECT rider_id, COUNT(*) AS n FROM orders"
                f" WHERE rider_id IS NOT NULL AND status IN ({placeholders})"
                f" GROUP BY rider_id",
                ACTIVE_STATES,
            )
        }
        candidates = {}
        for row in rows:
            if row["id"] in exclude or row["id"] in busy_with_offer:
                continue
            last_ping = row["last_ping"] or 0
            if now - last_ping > settings.rider_offline_after_s:
                continue
            if active_counts.get(row["id"], 0) >= int(row["capacity"]):
                continue
            candidates[row["id"]] = True
        return rider_index.near(lat, lng, settings.dispatch_radius_m, candidates.keys())

    def _already_offered(self, order_id: str) -> set[str]:
        rows = db.query("SELECT rider_id FROM offers WHERE order_id = ?", (order_id,))
        return {row["rider_id"] for row in rows}

    def publish_order(self, order_id: str, kind: str, **extra) -> None:
        order = db.one("SELECT * FROM orders WHERE id = ?", (order_id,))
        if order is None:
            return
        payload = {
            "type": kind,
            "order_id": order_id,
            "status": order["status"],
            "payment_status": order["payment_status"],
            "rider_id": order["rider_id"],
            "at": time.time(),
            **extra,
        }
        hub.publish(f"order:{order_id}", payload)

    # the work ------------------------------------------------------------
    async def _dispatch(self, order_id: str) -> None:
        async with self._order_lock(order_id):
            order = db.one("SELECT * FROM orders WHERE id = ?", (order_id,))
            if order is None or order["status"] != "READY" or order["rider_id"]:
                return
            tried = self._already_offered(order_id)
            lat = order["pickup_lat"] if order["pickup_lat"] is not None else order["drop_lat"]
            lng = order["pickup_lng"] if order["pickup_lng"] is not None else order["drop_lng"]
            if lat is None or lng is None:
                self._note_no_rider(order_id, "no_location")
                return

            while True:
                candidates = self.available_riders(lat, lng, tried)
                if not candidates:
                    self._note_no_rider(order_id, "no_rider_available")
                    await asyncio.sleep(settings.dispatch_retry_s)
                    fresh = db.one("SELECT status, rider_id FROM orders WHERE id = ?", (order_id,))
                    if fresh is None or fresh["status"] != "READY" or fresh["rider_id"]:
                        return
                    tried = self._already_offered(order_id)
                    # If every available rider in radius was already tried and
                    # timed out, start a fresh round rather than spinning forever.
                    if tried and not self.available_riders(lat, lng, tried):
                        tried = set()
                    continue

                rider_id, distance = candidates[0]
                offer_id = self._create_offer(order_id, rider_id, distance)
                event = asyncio.Event()
                self._offer_events[offer_id] = event
                try:
                    await asyncio.wait_for(event.wait(), timeout=settings.offer_timeout_s)
                except asyncio.TimeoutError:
                    db.execute(
                        "UPDATE offers SET status = 'expired', resolved_at = ? WHERE id = ? AND status = 'pending'",
                        (time.time(), offer_id),
                    )
                    self.publish_order(order_id, "offer_expired", offer_id=offer_id, rider_id=rider_id)
                    tried.add(rider_id)
                    continue
                finally:
                    self._offer_events.pop(offer_id, None)

                # accepted: accept_offer() already reserved the slot and
                # published the rider_assigned event.
                return

    def _create_offer(self, order_id: str, rider_id: str, distance_m: float) -> str:
        offer_id = db.new_id("off")
        now = time.time()
        db.execute(
            "INSERT INTO offers (id, order_id, rider_id, status, distance_m, created_at, expires_at)"
            " VALUES (?, ?, ?, 'pending', ?, ?, ?)",
            (offer_id, order_id, rider_id, distance_m, now, now + settings.offer_timeout_s),
        )
        self.publish_order(order_id, "offer_sent", offer_id=offer_id, rider_id=rider_id,
                           distance_m=round(distance_m, 1))
        return offer_id

    def _note_no_rider(self, order_id: str, reason: str) -> None:
        db.execute("UPDATE orders SET delay_reason = ?, updated_at = ? WHERE id = ?",
                   (reason, time.time(), order_id))
        self.publish_order(order_id, "awaiting_rider", reason=reason)

    # acceptance ----------------------------------------------------------
    def accept_offer(self, rider_id: str, offer_id: str) -> dict:
        """Called by the accept endpoint. Returns the assigned order or raises."""
        now = time.time()
        with db.transaction() as conn:
            offer = conn.execute("SELECT * FROM offers WHERE id = ?", (offer_id,)).fetchone()
            if offer is None or offer["rider_id"] != rider_id:
                raise LookupError("offer_not_found")
            if offer["status"] != "pending":
                raise ValueError(f"offer_{offer['status']}")
            if now > offer["expires_at"]:
                conn.execute("UPDATE offers SET status = 'expired', resolved_at = ? WHERE id = ? AND status = 'pending'",
                             (now, offer_id))
                conn.commit()
                raise TimeoutError("offer_expired")

            order = conn.execute("SELECT * FROM orders WHERE id = ?", (offer["order_id"],)).fetchone()
            if order is None:
                raise LookupError("order_not_found")
            if order["rider_id"]:
                conn.execute("UPDATE offers SET status = 'lost', resolved_at = ? WHERE id = ? AND status = 'pending'",
                             (now, offer_id))
                conn.commit()
                raise ValueError("order_already_assigned")
            if order["status"] != "READY":
                raise ValueError(f"order_{order['status'].lower()}")

            capacity_row = conn.execute("SELECT capacity FROM riders WHERE id = ?", (rider_id,)).fetchone()
            capacity = int(capacity_row["capacity"]) if capacity_row else settings.default_rider_capacity
            active_row = conn.execute(
                f"SELECT COUNT(*) AS n FROM orders WHERE rider_id = ? AND status IN ({','.join('?' * len(ACTIVE_STATES))})",
                (rider_id, *ACTIVE_STATES),
            ).fetchone()
            if (int(active_row["n"]) if active_row else 0) >= capacity:
                raise ValueError("rider_at_capacity")

            offer_cur = conn.execute(
                "UPDATE offers SET status = 'accepted', resolved_at = ? WHERE id = ? AND status = 'pending'",
                (now, offer_id),
            )
            if offer_cur.rowcount != 1:
                raise ValueError("offer_already_resolved")
            order_cur = conn.execute(
                "UPDATE orders SET rider_id = ?, updated_at = ? WHERE id = ? AND rider_id IS NULL",
                (rider_id, now, order["id"]),
            )
            if order_cur.rowcount != 1:
                conn.execute("UPDATE offers SET status = 'lost', resolved_at = ? WHERE id = ?",
                             (now, offer_id))
                conn.commit()
                raise ValueError("order_already_assigned")
            assigned = conn.execute("SELECT * FROM orders WHERE id = ?", (order["id"],)).fetchone()

        event = self._offer_events.get(offer_id)
        if event is not None and self._loop is not None:
            self._loop.call_soon_threadsafe(event.set)
        self.publish_order(order["id"], "rider_assigned", rider_id=rider_id, offer_id=offer_id)
        return dict(assigned)

    def release_rider(self, rider_id: str) -> None:
        self._order_locks.pop(rider_id, None)


dispatcher = Dispatcher()
