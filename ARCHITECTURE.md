# Architecture

## The shape

```
                    ┌──────────────────────────────────────────────┐
   customer  ──────▶│  Order API        /api/orders, /status        │
   restaurant ─────▶│  Auth             JWT, roles                  │
   rider     ──────▶│  Rider API        /location, /offers, accept  │
                    └───────────────┬──────────────────────────────┘
                                    │ status becomes READY
                                    ▼
                    ┌──────────────────────────────┐
                    │  Dispatch worker (asyncio)   │
                    │  queue ─▶ offer ─▶ wait 30s  │
                    │           └▶ expire, next    │
                    └───────┬──────────────┬───────┘
                            │              │
                   offers   │              │ assignment
                            ▼              ▼
                    ┌──────────────┐  ┌──────────────────┐
   provider ───────▶│ Payments     │  │ Location store   │
   webhook          │ HMAC + dedupe│  │ grid + SQLite    │
                    └──────┬───────┘  └────────┬─────────┘
                           │                   │ ping
                           ▼                   ▼
                    ┌────────────────────────────────────┐
                    │ Event hub ─▶ SSE /api/orders/{id}/track │
                    └────────────────────────────────────┘
```

Nothing dispatches inside an HTTP request. The order status endpoint writes the
new state, appends an event row, publishes to the hub, and hands the order id to
the dispatch queue. The response goes back immediately.

## Data model

```
users(id, role, name, phone, created_at)
restaurants(id, user_id, name, lat, lng)
riders(id, user_id, name, capacity, lat, lng, last_ping, status)
orders(id, customer_id, restaurant_id, rider_id, status, payment_status,
       total, currency, idempotency_key UNIQUE, pickup_lat, pickup_lng,
       drop_lat, drop_lng, delay_reason, created_at, updated_at)
offers(id, order_id, rider_id, status, distance_m, created_at, expires_at, resolved_at)
order_events(id, order_id, status, actor, note, at)
location_pings(id, rider_id, lat, lng, at)
webhook_events(id PRIMARY KEY, type, order_id, amount, received_at)
```

`offers.status` is the audit trail of dispatch: `pending`, `accepted`,
`expired`, `lost`. An order that was offered five times has five rows, which is
how "who was asked and who said no" survives.

`webhook_events.id` is the provider's event id and the primary key. That single
constraint is the whole replay defence.

## How the four dispatch guarantees are kept

**Never two riders for one order.** Exactly one dispatch task exists per order
(a per-order `asyncio.Lock` plus a queue that only gets an order id when it
becomes READY). Assignment is `UPDATE orders SET rider_id = ? WHERE id = ? AND
rider_id IS NULL`, and the row is re-read afterwards: if the rider id did not
stick, someone else won and the loser gets a 409.

**Never over capacity.** Capacity is counted from `orders` in the same step that
assigns, and checked again before an offer is even created, so a rider carrying
two orders is not offered a third.

**An offer expires in 30 seconds.** The worker waits on an `asyncio.Event` with
`wait_for(timeout=30)`. On timeout the offer is marked `expired`, the order
moves to the next-nearest rider, and a late accept answers 409 `offer_expired`.

**Riders go offline after 60 silent seconds.** A ping updates `last_ping`; the
candidate query ignores riders whose last ping is older than the window, and the
same check runs again at assignment time.

## Why SSE and not WebSocket

The stream is one-way: status changes, rider position, ETA. SSE gives that with
plain HTTP, survives proxies, and reconnects on its own. A WebSocket would buy
bidirectionality this backend does not need.

## Trade-offs, stated plainly

| Decision | Why | What it costs |
| --- | --- | --- |
| SQLite, one process | no second service to host, every query is indexed by key or rider | no horizontal scale; a second replica needs Postgres and a shared queue |
| In-memory grid for nearest riders | a 3km radius lookup touches nine ~550m cells instead of every rider | rebuilt from last pings on boot; no cross-process sharing |
| Async dispatch worker in the API process | one deployable, no broker to run | a restart drops in-flight offers; a real system would use a durable queue |
| Sequential offers per order | simple, auditable, no thundering herd | a slow chain of expiries can delay one order by 30s per rider |
| Deterministic support layer | answers can only say what tools returned, and it runs with no LLM key | less fluent than an LLM; the tool schema is ready for one to sit behind |
| Dev login endpoint | the walkthrough and the automated suite need a token without an SMS | must be replaced by the OTP flow in production |

## What would change at 50,000 orders a day

1. Postgres for orders and offers, with `SELECT ... FOR UPDATE SKIP LOCKED` on
   the dispatch queue so several workers can share the load.
2. Redis GEO for rider positions and Redis streams for the offer queue, so
   dispatch survives a restart.
3. Partition `location_pings` by day and drop old partitions; only the last ping
   per rider matters for dispatch.
4. A dedicated tracking gateway so SSE connections do not compete with API
   workers for the same process.
