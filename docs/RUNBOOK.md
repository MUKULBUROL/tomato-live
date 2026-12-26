# Runbook

Everything needed to run this service from a cold machine, exercise every path
it has, and know what each answer means. Nothing here is aspirational: if a
route or a status code is in this file, it is in the code.

---

## 1. Run it locally

```bash
git clone <repo>
cd tomato-live
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000
```

Open <http://localhost:8000/docs>. `GET /healthz` should answer
`{"status":"ok",...}`.

**Docker**

```bash
docker build -t tomato-live .
docker run -p 8000:8000 -e EVAL_MODE=true -e PAYMENT_WEBHOOK_SECRET=whsec_aiopen_r2_test tomato-live
```

**Deploy on Render** — `render.yaml` is in the repo: New → Blueprint → pick the
repo. It sets `EVAL_MODE=true`, `PAYMENT_WEBHOOK_SECRET=whsec_aiopen_r2_test`,
generates `JWT_SECRET`, and puts SQLite in `/tmp`. Free instances sleep after
15 minutes idle; the first request after that takes a few seconds, so keep it
warm with an external ping every 10 minutes if the evaluation window matters.

---

## 2. Environment variables

| Variable | Default | What it changes |
| --- | --- | --- |
| `JWT_SECRET` | `dev-secret-change-me` | signs every token; change in production |
| `JWT_TTL_S` | `43200` | token lifetime |
| `DATABASE_PATH` | `tomato.db` | SQLite file |
| `EVAL_MODE` | `false` (`.env.example` sets `true`) | enables `/api/eval/actors` and `/api/eval/reset`; when off both return 404 |
| `PAYMENT_WEBHOOK_SECRET` | `whsec_aiopen_r2_test` | HMAC secret for webhook verification |
| `DISPATCH_RADIUS_M` | `3000` | how far dispatch looks for a rider |
| `OFFER_TIMEOUT_S` | `30` | how long a rider has to accept |
| `RIDER_OFFLINE_AFTER_S` | `60` | silence before a rider counts as offline |
| `RIDER_CAPACITY` | `2` | orders one rider may carry at once |
| `RIDER_SPEED_MPS` | `6.0` | used for the ETA |
| `DISPATCH_RETRY_S` | `10` | wait before retrying an order with no riders |
| `SSE_IDLE_CLOSE_S` | `900` | the tracking stream closes itself after this long without a status change |
| `RATE_LIMIT_LOGIN_PER_MIN` | `60` | fixed window on `POST /api/auth/login`; 0 disables |
| `RATE_LIMIT_WEBHOOK_PER_MIN` | `600` | fixed window on the payment webhook; 0 disables |

---

## 3. Sixty-second smoke test

```bash
BASE=http://localhost:8000
curl -s $BASE/healthz

# two riders, one restaurant, one customer, all near the same point
curl -s -X POST $BASE/api/eval/actors -H 'Content-Type: application/json' \
  -d '{"riders":2,"restaurants":1,"customers":1,"near":{"lat":12.9716,"lng":77.5946},"rider_capacity":2}'
```

Copy `customers[0].token`, `restaurants[0].id`, `restaurants[0].token`,
`riders[0].token` and `riders[0].id` out of that response; the walkthrough below
uses them.

---

## 4. Every path, in order

Set the variables from step 3 first:

```bash
CUSTOMER=<customers[0].token>; REST_ID=<restaurants[0].id>
RESTAURANT=<restaurants[0].token>; RIDER=<riders[0].id>; RIDER_TOKEN=<riders[0].token>
```

### 4.1 A rider starts reporting position

```bash
curl -s -X POST $BASE/api/riders/$RIDER/location -H "Authorization: Bearer $RIDER_TOKEN" \
  -H 'Content-Type: application/json' -d '{"lat":12.9717,"lng":77.5947}'
```

Returns `{"rider_id":...,"lat":...,"lng":...,"at":...,"status":"available"}`.
This updates the SQLite row, appends a `location_pings` row, and moves the rider
in the in-memory grid used for nearest-rider lookups.

### 4.2 The customer places an order

```bash
curl -s -X POST $BASE/api/orders -H "Authorization: Bearer $CUSTOMER" \
  -H 'Idempotency-Key: demo-1' -H 'Content-Type: application/json' \
  -d "{\"restaurant_id\":\"$REST_ID\",\"total\":250,\"drop\":{\"lat\":12.9750,\"lng\":77.6000}}"
```

201 with `{"id","status":"PLACED","total":250,"payment_status":"pending",...}`.
Send the same `Idempotency-Key` again: 200 with the same id and
`"duplicate": true`, no second order.

### 4.3 The provider confirms payment

```bash
python3 - <<'PY'
import hashlib, hmac, json, time, urllib.request
secret = "whsec_aiopen_r2_test"
body = json.dumps({"id":"evt_demo_1","type":"payment.succeeded",
                   "data":{"order_id":"<ORDER_ID>","amount":250}}).encode()
ts = int(time.time())
sig = hmac.new(secret.encode(), f"{ts}.".encode()+body, hashlib.sha256).hexdigest()
req = urllib.request.Request("http://localhost:8000/api/payments/webhook", data=body, method="POST")
req.add_header("Content-Type","application/json"); req.add_header("X-Signature", f"t={ts},v1={sig}")
print(urllib.request.urlopen(req).read().decode())
PY
```

`{"status":"processed","id":"evt_demo_1","order_id":"..."}`. Send it again with
the same `id`: `{"status":"duplicate",...}`, and nothing is applied twice.

### 4.4 Restaurant accepts, then marks it ready

```bash
curl -s -X POST $BASE/api/orders/<ORDER_ID>/status -H "Authorization: Bearer $RESTAURANT" \
  -H 'Content-Type: application/json' -d '{"status":"ACCEPTED"}'
curl -s -X POST $BASE/api/orders/<ORDER_ID>/status -H "Authorization: Bearer $RESTAURANT" \
  -H 'Content-Type: application/json' -d '{"status":"READY"}'
```

`READY` is what starts dispatch: the order id goes on the worker queue and the
HTTP response returns immediately.

### 4.5 The rider sees the offer and accepts it

```bash
curl -s $BASE/api/riders/$RIDER/offers -H "Authorization: Bearer $RIDER_TOKEN"
# {"offers":[{"offer_id":"off_...","order_id":"ord_..."}]}

curl -s -X POST $BASE/api/riders/$RIDER/offers/<OFFER_ID>/accept \
  -H "Authorization: Bearer $RIDER_TOKEN"
# {"offer_id":"...","order_id":"...","status":"READY","rider_id":"...","accepted":true}
```

If the 30 seconds passed: `409 {"error":{"code":409,"message":"offer_expired"}}`.

### 4.6 The customer watches it

```bash
curl -N "$BASE/api/orders/<ORDER_ID>/track?token=$CUSTOMER"
```

Events in order: `snapshot`, then `eta` and `status` / `rider_assigned` as they
happen, then `closed` when the order is delivered or cancelled. `eta` carries
`distance_m`, `eta_seconds` and the rider's last position.

### 4.7 The rider completes the delivery

```bash
curl -s -X POST $BASE/api/orders/<ORDER_ID>/status -H "Authorization: Bearer $RIDER_TOKEN" \
  -H 'Content-Type: application/json' -d '{"status":"PICKED_UP"}'
curl -s -X POST $BASE/api/orders/<ORDER_ID>/status -H "Authorization: Bearer $RIDER_TOKEN" \
  -H 'Content-Type: application/json' -d '{"status":"DELIVERED"}'
```

### 4.8 Support answers from the data

```bash
curl -s -X POST $BASE/api/support/ask -H "Authorization: Bearer $CUSTOMER" \
  -H 'Content-Type: application/json' -d '{"order_id":"<ORDER_ID>","question":"why is it late?"}'
```

`{"answer":"...","tools_used":["get_order","get_timeline"],"grounded":true}`.
An unknown order id answers `"grounded": false` and says it cannot find the
order, which is the point: it never invents a status.

### 4.9 Ops classifies the delay (admin)

```bash
ADMIN=$(curl -s -X POST $BASE/api/auth/login -H 'Content-Type: application/json' \
  -d '{"role":"admin"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')
curl -s -X POST $BASE/api/support/classify-delay -H "Authorization: Bearer $ADMIN" \
  -H 'Content-Type: application/json' -d '{"order_id":"<ORDER_ID>"}'
# {"found":true,"reason":"no_rider_available","source":"status"}
```

---

## 5. Test hooks (the automated suite)

Both exist only when `EVAL_MODE=true`.

`POST /api/eval/actors`

```json
{"riders": 100, "restaurants": 5, "customers": 40,
 "near": {"lat": 12.9716, "lng": 77.5946}, "rider_capacity": 2}
```

```json
{"riders":[{"id":"rid_...","token":"...","capacity":2}],
 "restaurants":[{"id":"res_...","token":"..."}],
 "customers":[{"id":"usr_...","token":"..."}],
 "near":{"lat":12.9716,"lng":77.5946},"rider_capacity":2}
```

Riders are created already reporting a position at `near`, so they are eligible
for dispatch immediately. `GET /api/riders/{id}/offers` then returns
`{"offers":[{"offer_id","order_id"}]}` exactly as the brief specifies.

`POST /api/eval/reset` wipes every table and returns `{"reset":true}`.

---

## 6. Webhook verification, exactly

- The header is `X-Signature: t=<unix seconds>,v1=<hex>`.
- The signed string is `<t>.<raw body bytes>`, HMAC-SHA256 with
  `PAYMENT_WEBHOOK_SECRET`, hex encoded.
- Checks, in order: header parses → HMAC matches → timestamp within 300 seconds
  → body is JSON → `id` present → `id` not already in `webhook_events`.
- Replays are acknowledged (`status: duplicate`) and not applied. A payment for
  an order that does not exist is recorded and answered
  `{"status":"unknown_order"}` rather than crashing.

---

## 7. Every failure answer

| Where | Status | Message | Why it happens |
| --- | --- | --- | --- |
| any authed route | 401 | `missing token` / `bad signature` / `token expired` | no or invalid bearer |
| any role route | 403 | `requires role: rider` | wrong role |
| `GET /api/orders/{id}` | 403 | `not your order` | a rider asking for an order not theirs |
| `GET /api/orders/{id}` | 404 | `order not found` | |
| `POST /api/orders` | 400 | `Idempotency-Key header is required` | |
| `POST /api/orders` | 422 | `unknown restaurant_id` / `total must be a positive number` / `drop.lat and drop.lng are required` / `drop coordinates out of range` | |
| `POST /api/orders/{id}/status` | 409 | `illegal transition PLACED -> DELIVERED` | state machine says no |
| `POST /api/orders/{id}/status` | 409 | `payment has not succeeded yet` | `ACCEPTED` before the webhook |
| `POST /api/orders/{id}/status` | 422 | `unknown status: X` | |
| `POST /api/riders/{id}/location` | 422 | `lat and lng are required` / `coordinates out of range` | |
| `POST /api/riders/{id}/location` | 403 | `not your rider id` | |
| `POST .../offers/{offer}/accept` | 404 | `offer_not_found` | wrong rider, or no such offer |
| `POST .../offers/{offer}/accept` | 409 | `offer_expired` | accepted after the 30s window |
| `POST .../offers/{offer}/accept` | 409 | `order_already_assigned` | another rider won the race |
| `POST .../offers/{offer}/accept` | 409 | `rider_at_capacity` | already carrying `capacity` orders |
| `POST .../offers/{offer}/accept` | 409 | `order_placed` / `order_accepted` | the order is not READY yet |
| `POST /api/payments/webhook` | 400 | `malformed X-Signature` / `body is not JSON` | |
| `POST /api/payments/webhook` | 401 | `invalid signature` / `signature timestamp outside tolerance` | forged or stale |
| `POST /api/payments/webhook` | 422 | `event id is required` | |
| `POST /api/support/ask` | 422 | `order_id is required` | |
| `/api/eval/*` | 404 | `not found` | `EVAL_MODE` is off |
| `POST /api/auth/login`, `POST /api/payments/webhook` | 429 | `rate limit exceeded` | too many calls in a minute from one address; `Retry-After` says how long |

Every error body has the same shape: `{"error": {"code": 409, "message": "..."}}`.

---

## 8. Dispatch, step by step, including the unhappy paths

1. `POST /status` to `READY` writes the order, appends an `order_events` row,
   publishes to the hub, and puts the order id on the queue. Nothing dispatches
   inside that request.
2. The worker takes the order id and creates one task per order. A per-order
   lock means two tasks can never work the same order.
3. Candidates: riders whose `last_ping` is inside 60 seconds, whose active order
   count is under `capacity`, who have not already been offered this order, and
   who are inside `DISPATCH_RADIUS_M` — from the in-memory grid, nearest first.
4. No candidates: `delay_reason = no_rider_available`, an `awaiting_rider` event
   is published, and the order is retried after `DISPATCH_RETRY_S`.
5. Candidate found: an `offers` row is written `pending` with `expires_at`, and
   an `offer_sent` event is published. The worker waits on an event for
   `OFFER_TIMEOUT_S`.
6. Timeout: the offer becomes `expired`, an `offer_expired` event is published,
   the rider is added to the exclusion set and the loop tries the next one.
7. Accept: the endpoint re-reads the offer and the order, checks the expiry and
   the capacity, writes `accepted`, and assigns with
   `UPDATE orders SET rider_id = ? WHERE id = ? AND rider_id IS NULL`. If the
   row did not change, someone else won: `409 order_already_assigned`.
8. A late accept after the worker expired the offer: `409 offer_expired`, and
   the order has already moved on.

---

## 9. The console

`GET /` serves the console. It is plain static files from `web/`, mounted after
every API route, so `/docs`, `/healthz` and `/api/*` still win.

- First visit opens the guided run. `?demo=off` suppresses it, `?demo=run` runs
  it immediately (used for screenshots and QA).
- The console needs a token for every read. The guided run creates one of each
  role through `/api/eval/actors`, which is why `EVAL_MODE=true` matters on the
  deployment.
- `scripts/demo_replay.py` makes exactly the calls the guided run makes, so the
  console can be verified without a browser:

```bash
python3 scripts/demo_replay.py --base http://localhost:8000   # 21/21 checks
```

## 10. Tests and load

```bash
pip install -r requirements-dev.txt
python3 -m pytest tests -q                      # 24 passed

# against a running server, eval mode on
python3 scripts/simulate.py --base http://localhost:8000 --orders 200 --riders 100 --minutes 2
```

The simulator creates the actors, moves 100 riders every 5 seconds, places
orders, pays them, accepts and readies them, and has riders accept what they are
offered. It prints the created count and the health snapshot at the end.

---

## 11. Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| No offers at all | no rider has pinged in the last 60s, or all are at capacity | `POST /api/riders/{id}/location`, check `GET /healthz` `riders_indexed` |
| Offers but no assignment | riders are not calling accept | `GET /api/riders/{id}/offers` then accept |
| `409 payment has not succeeded yet` | webhook not sent or signature wrong | replay 4.3 and check the secret |
| `404 not found` on `/api/eval/actors` | `EVAL_MODE` is off | set `EVAL_MODE=true` and restart |
| Stream connects then closes | order already delivered or cancelled, or `SSE_IDLE_CLOSE_S` elapsed | expected |
| Everything 401 after a redeploy | `JWT_SECRET` regenerated | log in again |
