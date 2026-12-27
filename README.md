# Tomato Live

Order dispatch and live tracking backend for a food delivery marketplace doing
50,000 orders a day in one city. An order that becomes ready is offered to the
nearest available rider within seconds, no order is ever offered to two riders
at once, no rider is loaded past capacity, and the customer watches the rider
move with an ETA that updates as pings arrive.

Live service: **https://tomato-live-h0we.onrender.com** (OpenAPI at [`/docs`](https://tomato-live-h0we.onrender.com/docs))

Where to look: this file for what it is and what state it is in,
[`ARCHITECTURE.md`](ARCHITECTURE.md) for the design and the trade-offs,
[`docs/RUNBOOK.md`](docs/RUNBOOK.md) for how to run it and what every route and
every error means.

## What is here

| Piece | Where | What it does |
| --- | --- | --- |
| Order API | `app/main.py` | create, read, state transitions |
| State machine | `app/state_machine.py` | the only place legal transitions are defined |
| Dispatch worker | `app/dispatch.py` | offers a ready order to riders, expires and retries |
| Location store | `app/geo.py`, `app/db.py` | pings, an in-memory grid for nearest-rider queries |
| Tracking | `app/main.py` (`/track`) | SSE stream of status, rider position, ETA |
| Payments | `app/payments.py` | signed webhook, replay-safe |
| Support | `app/support.py` | grounded answers over order data through tool calls |
| Test hooks | `app/main.py` (`/api/eval/*`) | actor factory for the automated suite |
| Console | `web/` | the dispatch console served at `/`, plain HTML/CSS/JS |
| Design | `docs/FRONTEND-DESIGN.md` | the console's design doc, written before the code |
| Replay | `scripts/demo_replay.py` | the console's guided run, without a browser |

## The console

The same deployable serves a console at `/`, so the live link is one URL for
both the API and the thing that exercises it. Plain HTML, CSS and JavaScript,
61KB total, no framework, no build step.

Eight screens — overview, orders, riders, dispatch, tracking, payments, support,
API — and a guided run that opens on first load and executes every mandatory
requirement once against the real API, showing the method, path, status and
response body for each step. It is not a video of the product; it is the product
being called.

The design reasoning, the inspiration and the budgets are in
[`docs/FRONTEND-DESIGN.md`](docs/FRONTEND-DESIGN.md).

## Documentation

| File | Covers |
| --- | --- |
| `README.md` | what is built, feature status, test logins, AI usage log |
| `ARCHITECTURE.md` | the diagram, the data model, dispatch guarantees, webhook verification, trade-offs |
| `docs/RUNBOOK.md` | cold start, environment variables, every endpoint in order with curl, the eval hooks, the failure catalogue, troubleshooting |

## Run it

```bash
pip install -r requirements.txt
cp .env.example .env          # optional, defaults work
uvicorn app.main:app --reload --port 8000
```

`EVAL_MODE=true` (the default in `.env.example`, and set on the live deployment)
enables `POST /api/eval/actors` and `POST /api/eval/reset`. With it off those
routes return 404.

## Test logins

The brief's flow is a phone OTP; for a backend the walkthrough needs a way in
without an SMS, so `POST /api/auth/login` mints a role token:

```bash
curl -s -X POST localhost:8000/api/auth/login \
  -H 'Content-Type: application/json' -d '{"role":"customer","name":"Demo Customer"}'
# {"token":"...","user_id":"usr_...","role":"customer"}

curl -s -X POST localhost:8000/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"role":"restaurant","name":"Demo Kitchen","lat":12.9716,"lng":77.5946}'
# also returns restaurant_id

curl -s -X POST localhost:8000/api/auth/login \
  -H 'Content-Type: application/json' -d '{"role":"rider","name":"Demo Rider"}'
# also returns rider_id

curl -s -X POST localhost:8000/api/auth/login \
  -H 'Content-Type: application/json' -d '{"role":"admin"}'
```

Every call after that takes `Authorization: Bearer <token>`.

## The whole flow, end to end

```bash
BASE=http://localhost:8000

# 1. actors (eval mode only)
curl -s -X POST $BASE/api/eval/actors -H 'Content-Type: application/json' \
  -d '{"riders":2,"restaurants":1,"customers":1,"near":{"lat":12.9716,"lng":77.5946},"rider_capacity":2}'

# 2. the customer places an order, with an idempotency key
curl -s -X POST $BASE/api/orders -H "Authorization: Bearer $CUSTOMER" \
  -H 'Idempotency-Key: demo-1' -H 'Content-Type: application/json' \
  -d '{"restaurant_id":"res_...","total":250,"drop":{"lat":12.9750,"lng":77.6000}}'

# 3. the provider confirms payment (signed), and only then can the restaurant accept
# 4. restaurant: ACCEPTED then READY  -> dispatch starts
# 5. rider: GET /api/riders/{id}/offers, then POST .../offers/{offer}/accept
# 6. customer: GET /api/orders/{id}/track?token=$CUSTOMER   (SSE)
```

## Endpoints

| Method | Path | Who | Notes |
| --- | --- | --- | --- |
| POST | `/api/orders` | customer | `Idempotency-Key` header required; repeat returns the same order with `duplicate: true` |
| GET | `/api/orders/{id}` | owner roles, admin | |
| POST | `/api/orders/{id}/status` | restaurant, rider, admin | legal transitions only; `ACCEPTED` requires payment |
| GET | `/api/orders/{id}/track` | owner roles, admin | SSE: `snapshot`, `status`, `eta`, `rider_assigned`, `closed` |
| POST | `/api/riders/{id}/location` | rider | every 5s in normal use |
| GET | `/api/riders/{id}/offers` | rider | pending, unexpired offers |
| POST | `/api/riders/{id}/offers/{offer_id}/accept` | rider | 409 `offer_expired` after the window |
| POST | `/api/payments/webhook` | provider | `X-Signature: t=...,v1=...` |
| POST | `/api/support/ask` | any role | grounded answer + `tools_used` |
| POST | `/api/support/classify-delay` | any signed-in role | ops classification |
| POST | `/api/eval/actors` | eval only | actor factory |
| GET | `/healthz`, `/docs` | anyone | |

Errors are always `{"error": {"code": 409, "message": "offer_expired"}}`.

## Feature status

| Requirement | State | Where |
| --- | --- | --- |
| M1 Auth and roles (JWT, validation, one error format) | done | `app/security.py`, error handler in `app/main.py` |
| M2 Order state machine, idempotent creation | done | `app/state_machine.py`, `/api/orders` |
| M3 Location pings, nearest-rider query, 60s offline rule | done | `app/geo.py`, `POST /api/riders/{id}/location` |
| M4 Dispatch: nearest free rider, 30s offer, no double assignment, capacity | done | `app/dispatch.py` |
| M5 Live tracking with updating ETA | done | `/api/orders/{id}/track` |
| M6 Signed payment webhook, replay-safe, order accepted only after payment | done | `app/payments.py` |
| M7 AI support grounded in order data, delay classification | done | `app/support.py` |
| G1 Integration tests for dispatch races | done | `tests/test_tomato.py` |
| G2 Simulator: 200 orders, 100 moving riders | done | `scripts/simulate.py` |
| Bonus: batching two orders per rider route | partially | capacity is enforced per rider; offers are still one order at a time |
| Bonus: surge-aware assignment | not done | |
| Bonus: rate limiting | done on the unauthenticated routes (login, webhook) | `app/ratelimit.py` |

## Tests

```bash
pip install -r requirements-dev.txt
python3 -m pytest tests -q      # 33 passed
```

What they cover, in the brief's language: roles and 401/403, one error shape,
idempotent creation, illegal transitions rejected, order not acceptable before
payment, forged and replayed and stale webhooks, nearest-rider dispatch, offer
expiry moving to the next rider, a late accept returning `offer_expired`,
capacity never exceeded, four concurrent accepts of one offer producing exactly
one assignment, a 20-order 12-rider race with no double assignment and no rider
over capacity, the tracking stream carrying a snapshot and an ETA, riders
falling offline after 60 silent seconds, grounded support answers, delay
classification, the login rate limit returning 429, and two waiting orders not
stacking their offers on the same rider.

## AI usage log

The brief allows any AI tool and asks where it helped. This is that log.

- **Scaffolding and first drafts.** The project layout, the FastAPI wiring, the
  SQLite schema and the test file were drafted with an AI assistant, then read
  and changed by me line by line.
- **Where it was wrong and I caught it.** The first dispatch implementation
  called `asyncio.Queue.put_nowait` straight from an HTTP handler. Handlers run
  in a threadpool and the worker runs on the event loop, so the worker never
  woke up and no offer was ever sent. The fix is `call_soon_threadsafe`, and
  the same bug existed on the accept side with `asyncio.Event.set`. A second
  one: the dispatcher singleton kept the queue and the loop reference from the
  previous app start, which made tests interfere with each other; the fix is to
  rebuild loop-bound state in `start()`.
- **Where I did not use it.** The dispatch invariants (one task per order, the
  assignment re-read, capacity checked inside the assigning step), the state
  machine table, and the decision to make the support layer deterministic
  rather than call an LLM with no key are my calls, and they are the parts the
  walkthrough asks about.
- **What I checked by hand.** Every test was run and read; two of them initially
  passed for the wrong reason (the SSE test hung until the stream got an idle
  close, and the dispatch race test only became meaningful once riders actually
  accepted offers).
- **What the console caught.** Three bugs the API tests could not: two elements
  sharing an id because a table was nested inside the wrapper with the same id,
  two form selects with no `name` so their values never reached the request, and
  a guided run that treated its own expected 409s as failures. All three were
  visible the moment the page ran, and none of them were visible from curl.
- **What load testing found that the tests did not.** The first dispatch version
  picked the nearest available rider without asking whether that rider already
  had an unexpired offer. With 120 orders and 60 riders, 22% were assigned and
  123 offers expired: every waiting order had queued onto the same nearest
  rider. Excluding riders holding a live offer took the same run to 120 of 120
  assigned, with no rider over capacity. That is now a test too.

## Known limits

- SQLite, one process. A second replica needs Postgres and a shared queue; the
  dispatch worker assumes it is the only one making offers.
- Location history is kept in SQLite for audit, but nearest-rider queries come
  from the in-memory grid, which is rebuilt from the last ping of each rider on
  boot. Redis GEO or PostGIS is the production answer; the interface would not
  change.
- `POST /api/auth/login` is a dev convenience. Production is the phone OTP flow.
