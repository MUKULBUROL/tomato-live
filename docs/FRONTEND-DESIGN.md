# Frontend design

Written before the code, as asked. This is the spec the implementation follows.

---

## 1. What this frontend is for

One page that lets a reviewer, or the walkthrough interviewer, see the backend
working with real data in under two minutes, and then poke at any single
feature themselves.

It is not a product UI for real customers. Nobody signs up, nobody pays. It is a
console over a live API, and its job is to make the API's behaviour legible:
what an order's state is right now, which rider is carrying it, what the
dispatch worker just did, and what the support answer was built from.

Two audiences, in order:

1. **The evaluator at first load.** They should not have to read a README to
   find something to click. A guided run should execute every mandatory feature
   once, against the real API, and show the request and the response for each
   step.
2. **The walkthrough interviewer.** They will ask "what happens if a rider
   accepts after the timeout" and then want to watch it happen. Every failure
   path must be reachable from the UI and must show the real error the API
   returned.

## 2. Inspiration, and what is borrowed from each

| Source | What we take | What we leave |
| --- | --- | --- |
| Onfleet's dispatch console (case study by Ivan Tolmachev) | The same reality shown at three levels of detail: a dense list, a selected-item panel, and a live map. Their framing of the design problem, "make it feel simple without hiding the power ops teams depend on", is exactly the tension here. | Their map-first layout. Without map tiles it would be decoration, so ours is a coordinate plot with real pings, not a street map. |
| Fleet, a logistics console template in the register of Samsara and project44 | The register: "light, dense and calm, with amber only where someone has to act". A KPI strip across the top, a list, a selected-item panel, and an attention queue for things that need a human. | The twelve-section nav. We have six screens, not a whole fleet product. |
| Linear's redesign write-ups | Restraint: one accent colour, typography doing the hierarchy work, no shadows competing with content, motion only where it explains a state change. | Their density level. This page is read once by a stranger, so it is calmer and roomier than an app used eight hours a day. |
| Stripe's dashboard conventions | The "you have not created anything yet" empty state that tells you exactly what to do next, and error messages that quote the API's own code. | Their charts. We have no time series worth charting. |

Concretely: **light, dense, calm; one accent; amber only for things that need
attention; numbers before prose; every error shown as the API returned it.**

## 3. Principles

1. **Real data only.** Every number on screen comes from a response. There is no
   fixture, no seeded client-side state, and no "demo mode" that fakes a status.
   If the API is down, the screen says so and shows the error.
2. **Show the wire.** The guided run displays the actual method, path, status
   and response body for each step. That is what makes it a test of the API
   rather than a video of one.
3. **No heavy motion.** Transitions are 120ms opacity and transform, or nothing.
   Nothing animates on a loop. `prefers-reduced-motion` removes the rest.
4. **Fast by construction.** No framework, no bundler, no web fonts, no images,
   no external requests. Target: under 60KB of JS and CSS combined, first
   contentful paint under one second on a cold free-tier instance after warm-up.
5. **Every state is designed.** Loading, empty, error, and success all have a
   place on screen. A spinner never replaces a layout.
6. **Keyboard first.** Everything clickable is tabbable, focus is visible, and
   the demo can be driven with the keyboard alone.

## 4. Information architecture

```
┌────────────────────────────────────────────────────────────────────┐
│ Tomato Live   ● live   Orders 3 · Riders 2 · Offers 1     Run demo │  top bar
├──────────┬─────────────────────────────────────────────────────────┤
│ Overview │  KPI strip: orders · assigned · offers pending · p95 ETA │
│ Orders   │  ───────────────────────────────────────────────────────│
│ Riders   │  attention queue (orders needing a human)               │
│ Dispatch │  orders table (status, rider, total, age)               │
│ Tracking │                                                          │
│ Payments │                                                          │
│ Support  │                                                          │
│ API      │                                                          │
└──────────┴─────────────────────────────────────────────────────────┘
```

Six screens, each one feature family:

| Screen | Answers | Calls |
| --- | --- | --- |
| Overview | what is happening right now | `/healthz`, order list, rider list |
| Orders | what state is each order in, and what can I do to it | `GET/POST /api/orders`, `POST /api/orders/{id}/status` |
| Riders | who is online, where, how loaded | rider location, offers, accept |
| Dispatch | what the worker is doing: offers sent, expired, accepted | offers, order events |
| Tracking | watch one order move, with ETA | `GET /api/orders/{id}/track` (SSE) |
| Payments | send a signed webhook, see it verified or rejected | `POST /api/payments/webhook` |
| Support | ask where/why, see the tools used | `/api/support/ask`, `/api/support/classify-delay` |
| API | the contract, and links to `/docs`, `/healthz`, `/metrics` | — |

## 5. The first-load guided run

A right-hand drawer, open on first visit only (remembered in `localStorage`),
titled "See every feature in about a minute". It has one primary button, **Run
the demo**, and a list of eight steps. Each step:

- states what it proves, in the brief's language,
- calls the real API,
- shows `METHOD path`, the HTTP status, and the response body (pretty-printed,
  truncated to a readable height),
- updates the screen behind it, so the step's effect is visible in the UI.

The steps, in order, mapped to the checklist:

| # | Step | Proves | Real calls |
| --- | --- | --- | --- |
| 1 | Create the cast | test hooks, auth roles | `POST /api/eval/actors` |
| 2 | Place an order | M2 idempotent creation | `POST /api/orders` twice with the same key; second returns 200 `duplicate: true` |
| 3 | Refuse it before payment | M6 payment gating | `POST /api/orders/{id}/status` → 409 `payment has not succeeded yet` |
| 4 | Pay | M6 webhook | signed `POST /api/payments/webhook`, then the same event again → `duplicate` |
| 5 | Accept and ready it | M2 state machine | `POST /status` twice, illegal move refused with 409 |
| 6 | Dispatch | M3, M4 | a rider pings, the offer appears, the nearest rider is chosen |
| 7 | Accept the offer | M4 | `POST .../accept`; capacity and expiry are real |
| 8 | Track it, then ask about it | M5, M7 | open the SSE stream, then `POST /api/support/ask` |

Each step is skippable and re-runnable. If a step fails, the drawer shows the
API's error and stops, rather than pretending to continue.

## 6. Visual system

**Type.** System stack (`-apple-system, Segoe UI, Roboto, Helvetica, Arial`).
Scale: 12 / 13 / 15 / 18 / 24 / 32. Numerals tabular for anything in a table.
Headings 600 weight, body 400, labels 500 with 0.01em tracking.

**Colour.** Neutral surface, one accent, one attention colour.

| Token | Light | Use |
| --- | --- | --- |
| `--bg` | `#fbfbfa` | page |
| `--surface` | `#ffffff` | cards, tables |
| `--line` | `#e8e7e4` | borders, dividers |
| `--ink` | `#17170f` | primary text |
| `--ink-2` | `#5f5e57` | secondary text |
| `--accent` | `#2f5d50` | links, primary buttons, active nav |
| `--attention` | `#a8621b` | things a human must act on |
| `--ok` | `#2f6f45` | delivered, accepted |
| `--danger` | `#a3372c` | errors, illegal transitions |

Status colours are semantic, not decorative: `PLACED` neutral, `ACCEPTED`
accent-tinted, `READY` attention, `PICKED_UP` accent, `DELIVERED` ok,
`CANCELLED` muted.

**Space.** 4px base, 8/12/16/24/32 steps. Cards 12px radius, 1px border, no
shadow except the demo drawer and the selected row.

**Motion.** 120ms `ease-out` on opacity and 2px translate, for panel and row
appearance. Nothing else. `prefers-reduced-motion: reduce` sets all durations to
0.

## 7. Components

- `TopBar` — product name, live dot, three counters, demo button.
- `Nav` — six items, current one marked by weight and an accent bar, not colour
  alone.
- `Kpi` — label, number, one-line qualifier.
- `Table` — sortable by clicking a header, sticky header, row selection, tabular
  numerals, empty and loading states inside the table body.
- `StatusPill` — dot + label, colour by state.
- `Drawer` — the guided run; focus-trapped, Escape closes, returns focus.
- `Wire` — the request/response viewer: method chip, path, status chip, body.
- `Callout` — inline error or attention message with the API's `error.code` and
  `error.message` verbatim.
- `Sparkline` — the rider's recent pings as a small path in the tracking screen.
  Pure SVG, no library.

## 8. Data and state

One store object, no framework:

```js
state = {
  session: { customer, restaurant, rider, admin },  // tokens from the demo
  orders: [], riders: [], selectedOrderId: null,
  stream: null,            // EventSource for tracking
  demo: { open, step, log: [] },
  errors: [],
}
```

- Every mutation goes through `api(method, path, body, token)` which returns
  `{ok, status, data}` and never throws. Errors land in `errors` and render as
  a `Callout` next to the thing that caused them.
- Polling: the overview refreshes every 5 seconds while the tab is visible, and
  stops when hidden (`visibilitychange`). The tracking screen uses SSE and no
  polling.
- Tokens live in memory only. A page reload asks the demo to create actors
  again; there is nothing to persist and nothing to leak.

## 9. Failure, empty and loading states

| Situation | What the screen shows |
| --- | --- |
| API unreachable | a full-width callout: "The API did not answer. `GET /healthz` failed with <error>", and a retry button |
| No orders yet | empty table body with one line: "No orders yet. Run the demo, or place one from Orders." |
| Illegal transition | the row shakes 0px (no animation), a `Callout` under the action with `409 illegal transition PLACED -> DELIVERED` |
| Offer expired | the offer row turns muted, pill reads `expired`, and the accept button is disabled with the reason |
| SSE closed | the tracking panel keeps the last known state and shows "stream closed: delivered" |
| Rate limited | `429` shown with the `Retry-After` seconds |

## 10. Performance budget

| Budget | Target | How |
| --- | --- | --- |
| JS + CSS, uncompressed | < 60KB | no framework, no polyfills |
| Requests on first paint | 1 document + 2 data calls | inline CSS, one JS module |
| Web fonts | 0 | system stack |
| Images | 0 | SVG only where needed |
| Animation frames on idle | 0 | no loops, no transitions on load |
| Interaction to next paint | < 100ms | no layout thrash: rows are keyed and updated in place |

## 11. Accessibility

- Every control reachable by Tab, visible `:focus-visible` ring in `--accent`.
- The drawer traps focus and restores it on close; `Escape` closes.
- Status is never colour alone: pill text names the state.
- Tables use `th[scope]`, and the selected row sets `aria-selected`.
- Live regions: the demo log and the tracking panel are `aria-live="polite"`.
- Contrast: body text 12.6:1, secondary 5.1:1, accent on white 6.4:1.
- Reduced motion honoured globally.

## 12. Implementation plan

```
web/
  index.html        one document, semantic landmarks
  styles.css        tokens + layout + components, ~450 lines
  app.js            store, api client, render functions, ~700 lines
  screens/*.js      one module per screen, plain functions returning DOM
```

Served by FastAPI as static files at `/` with the API on the same origin, so no
CORS and no separate deploy. The existing JSON landing page moves to `/api`.

Order of work:
1. Shell: top bar, nav, routing by hash, API client with error rendering.
2. Orders + Riders: the two tables and the status actions.
3. Demo drawer: the eight steps, each with its wire view.
4. Tracking: SSE panel, ETA, sparkline.
5. Payments and Support panels.
6. Polish: empty states, keyboard pass, reduced motion, Lighthouse check.

## 13. Deliberately out of scope

- No map tiles, no geocoding: a coordinate plot with real pings, honestly
  labelled.
- No login or signup: the dev login from the README is exposed as three role
  buttons, labelled as the dev login.
- No charts of history: the API keeps order events, and the timeline shows them;
  a time-series chart would be decoration.
- No dark mode in this pass. The tokens are ready for it, the time is not.
