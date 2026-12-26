"""SQLite storage. One connection, one lock, WAL on.

SQLite is the honest choice for a single-deployable service: no extra service
to host, and every query here is indexed by primary key or rider id. The
trade-off is documented in ARCHITECTURE.md: a second replica needs Postgres.
"""
from __future__ import annotations

import contextlib
import sqlite3
import threading
import time
import uuid

from .config import settings

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    role TEXT NOT NULL,
    name TEXT NOT NULL,
    phone TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS restaurants (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    name TEXT NOT NULL,
    lat REAL NOT NULL,
    lng REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS riders (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    name TEXT NOT NULL,
    capacity INTEGER NOT NULL,
    lat REAL,
    lng REAL,
    last_ping REAL,
    status TEXT NOT NULL DEFAULT 'offline'
);
CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    restaurant_id TEXT NOT NULL,
    rider_id TEXT,
    status TEXT NOT NULL,
    payment_status TEXT NOT NULL DEFAULT 'pending',
    total REAL NOT NULL,
    currency TEXT NOT NULL DEFAULT 'INR',
    idempotency_key TEXT,
    pickup_lat REAL,
    pickup_lng REAL,
    drop_lat REAL,
    drop_lng REAL,
    delay_reason TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS orders_customer_idempotency_idx
    ON orders(customer_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE TABLE IF NOT EXISTS offers (
    id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL,
    rider_id TEXT NOT NULL,
    status TEXT NOT NULL,
    distance_m REAL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    resolved_at REAL
);
CREATE INDEX IF NOT EXISTS offers_rider_idx ON offers(rider_id, status);
CREATE INDEX IF NOT EXISTS offers_order_idx ON offers(order_id, status);
CREATE TABLE IF NOT EXISTS order_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL,
    status TEXT NOT NULL,
    actor TEXT,
    note TEXT,
    at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS order_events_idx ON order_events(order_id, at);
CREATE TABLE IF NOT EXISTS location_pings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rider_id TEXT NOT NULL,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS pings_rider_idx ON location_pings(rider_id, at);
CREATE TABLE IF NOT EXISTS webhook_events (
    id TEXT PRIMARY KEY,
    type TEXT,
    order_id TEXT,
    amount REAL,
    received_at REAL NOT NULL
);
"""


def connect() -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            _conn = sqlite3.connect(settings.database_path, check_same_thread=False)
            _conn.row_factory = sqlite3.Row
            _conn.execute("PRAGMA journal_mode=WAL")
            _conn.execute("PRAGMA synchronous=NORMAL")
            _conn.executescript(SCHEMA)
            _conn.commit()
        return _conn


def reset() -> None:
    """Drop every row. Used by the tests and by /api/eval/reset."""
    conn = connect()
    with _lock:
        for table in ("users", "restaurants", "riders", "orders", "offers",
                      "order_events", "location_pings", "webhook_events"):
            conn.execute(f"DELETE FROM {table}")
        conn.commit()


def query(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    conn = connect()
    with _lock:
        return conn.execute(sql, params).fetchall()


def one(sql: str, params: tuple = ()) -> sqlite3.Row | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: tuple = ()) -> None:
    conn = connect()
    with _lock:
        conn.execute(sql, params)
        conn.commit()


def executemany(sql: str, rows: list[tuple]) -> None:
    if not rows:
        return
    conn = connect()
    with _lock:
        conn.executemany(sql, rows)
        conn.commit()


@contextlib.contextmanager
def transaction():
    """Hold the SQLite lock across a read-check-write sequence."""
    conn = connect()
    with _lock:
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def now() -> float:
    return time.time()
