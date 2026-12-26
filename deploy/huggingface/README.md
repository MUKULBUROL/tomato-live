---
title: Tomato Live
emoji: 🍅
colorFrom: green
colorTo: gray
sdk: docker
app_port: 8000
pinned: false
---

# Tomato Live

Order dispatch and live tracking backend for a food delivery marketplace, plus
the console that exercises it.

This Space runs the repository's own `Dockerfile`. The API is at `/api`, the
OpenAPI docs at `/docs`, and the console at `/`.

Environment (set in the Space settings):

- `EVAL_MODE=true` so the automated suite and the console's guided run can
  create actors.
- `PAYMENT_WEBHOOK_SECRET=whsec_aiopen_r2_test`, the value the brief pins.
- `JWT_SECRET` — any long random string.
- `DATABASE_PATH=/tmp/tomato.db`.
