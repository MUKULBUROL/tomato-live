# Submission copy

## Three lines on what you built (paste into the form, 600 char limit)

A food-delivery backend for 50,000 orders a day: order API, an async dispatch
worker that offers a ready order to the nearest free rider and moves on after
30 seconds, rider location ingestion with a 60-second offline rule, and a live
SSE tracking stream with an ETA that updates as pings arrive.

Dispatch is safe under load: one task per order, assignment is a conditional
update so two riders can never take the same order, and capacity is checked in
the same step.

Payments are a signed webhook verified and de-duplicated by event id, and the
support endpoint answers only from real order data through tool calls.

## Repo description (one line)

Order dispatch and live tracking backend for a food delivery marketplace:
nearest-rider dispatch, 30s offer windows, SSE tracking with ETA, signed
payment webhooks, grounded support answers.

## Repo name

tomato-live
