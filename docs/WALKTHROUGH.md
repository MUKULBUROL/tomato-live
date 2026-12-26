# Walkthrough notes

Fifteen to twenty minutes, one attempt, camera on. They ask how the code is
structured, what broke and how it was fixed, and where AI helped. Short answers.

## The three they always ask

**How do you prevent double assignment?**
One dispatch task per order, behind a per-order lock, so two tasks never work
the same order. The assignment itself is `UPDATE orders SET rider_id = ? WHERE
id = ? AND rider_id IS NULL`, then the row is re-read; if the rider id did not
stick, someone else won and this accept returns 409 `order_already_assigned`.
Four simultaneous accepts of one offer produce exactly one 200, and there is a
test for it.

**What happens when a rider accepts after the timeout?**
The worker expired the offer at 30 seconds and moved the order to the next
nearest rider. The accept endpoint re-reads the offer, sees it is no longer
`pending` or sees `expires_at` in the past, marks it expired and returns 409
`offer_expired`. Nothing is overwritten and the rider learns immediately.

**How do location writes scale?**
A ping does two things: appends a row to `location_pings` (indexed on rider and
time, and the table would be partitioned by day in production), and updates one
cell in an in-memory grid of about 550 metre cells. A nearest-rider query
touches nine cells instead of scanning riders. At 50,000 orders a day the write
path is a single append, and the same interface swaps to Redis GEO without the
API changing.

## The rest, in the order they usually ask

**Why is dispatch not in the request?** Because a ready order must not wait on
a rider search. The status endpoint writes, appends an event, publishes, and
puts the order id on a queue. The response returns in milliseconds.

**What if there are no riders?** `delay_reason = no_rider_available`, an
`awaiting_rider` event on the tracking stream, and a retry every 10 seconds
until someone accepts.

**How is capacity enforced?** Active orders per rider are counted from the
orders table in the same step that assigns, and checked again before an offer is
created, so a rider carrying two never gets a third offer.

**How do you know a rider is offline?** No ping for 60 seconds. The candidate
query excludes them, and the check runs again at assignment time.

**What stops a replayed payment?** The provider's event id is the primary key of
`webhook_events`. A replay is acknowledged and not applied. The signature also
carries a timestamp, and anything older than five minutes is rejected.

**Why can the support answer be trusted?** It has no free-text path to a status.
Every sentence is rendered from a tool result (`get_order`, `get_timeline`,
`get_rider_position`), and an unknown order answers that it cannot find the
order instead of guessing.

**What broke while building this, and what did you learn?** The first dispatch
version called `asyncio.Queue.put_nowait` from an HTTP handler. Handlers run in
a threadpool and the worker runs on the event loop, so the worker never woke up
and no offer was ever sent. The same bug was on the accept side with
`asyncio.Event.set`. The fix is `call_soon_threadsafe`, and the lesson is that a
thread boundary inside one process is a real boundary. Second: the dispatcher
kept its queue and loop reference across app starts, which made tests interfere
with each other until `start()` began rebuilding loop-bound state.

**Where did AI help, and where did you check it?** It drafted the layout, the
schema and the tests. I checked the two places a plausible answer is wrong: the
concurrency invariants, which are now tests, and the SSE stream, which hung
until I added an idle close and made the test read to the end.

**What would you do next?** Postgres with `FOR UPDATE SKIP LOCKED` on the
dispatch queue so several workers can share the load, Redis GEO for positions,
partitioned ping history, and batching two orders on one rider route, which is
the bonus item that is only half done.

## Numbers to have ready

- 20 tests, all passing, about 15 seconds.
- Simulator: 200 orders, 100 moving riders, one command.
- Load run: 120 orders, 60 riders, 100% assigned, max 2 orders per rider, zero double assignment.
- Offer window 30s, offline at 60s silence, capacity 2, radius 3km.
- Live link reports its own state at `/healthz`.
