"""Replay the console's guided run against a running server.

The console makes exactly these calls; this script proves the contract they
depend on, without a browser. Use it against localhost or against the live URL.

    python3 scripts/demo_replay.py --base https://tomato-live-h0we.onrender.com
"""
import argparse
import hashlib
import hmac
import json
import sys
import time
import urllib.error
import urllib.request

SECRET = "whsec_aiopen_r2_test"
NEAR = {"lat": 12.9716, "lng": 77.5946}
results = []


def call(base, method, path, body=None, token=None, headers=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    request = urllib.request.Request(base + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            payload = response.read()
            return response.status, (json.loads(payload) if payload else {})
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        try:
            return exc.code, json.loads(payload)
        except Exception:
            return exc.code, {"raw": payload.decode("utf-8", "replace")[:200]}


def check(name, condition, detail=""):
    results.append((name, bool(condition), detail))
    print(f"{'PASS' if condition else 'FAIL'}  {name}" + (f"  — {detail}" if detail and not condition else ""))


def sign(body: bytes, secret: str = SECRET) -> str:
    timestamp = int(time.time())
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return f"timestamp={timestamp}", f"t={timestamp},v1={digest}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:8000")
    args = parser.parse_args()
    base = args.base.rstrip("/")

    status, health = call(base, "GET", "/healthz")
    check("healthz answers", status == 200 and health.get("status") == "ok", str(health)[:120])
    check("eval hooks enabled", health.get("eval_mode") is True, "EVAL_MODE must be true on the deployment")

    status, cast = call(base, "POST", "/api/eval/actors", {
        "riders": 3, "restaurants": 1, "customers": 1, "near": NEAR, "rider_capacity": 2,
    })
    check("eval actors create the cast", status == 200 and len(cast.get("riders", [])) == 3, str(cast)[:160])
    customer = cast["customers"][0]["token"]
    restaurant = cast["restaurants"][0]
    riders = cast["riders"]

    status, admin = call(base, "POST", "/api/auth/login", {"role": "admin", "name": "replay"})
    check("admin login", status == 200 and admin.get("token"), str(admin)[:120])
    admin_token = admin["token"]

    order_body = {"restaurant_id": restaurant["id"], "total": 249, "drop": {"lat": 12.9750, "lng": 77.6000}}
    status, order = call(base, "POST", "/api/orders", order_body, token=customer,
                         headers={"Idempotency-Key": "replay-key-1"})
    check("order created", status == 201 and order.get("status") == "PLACED", str(order)[:160])
    order_id = order["id"]

    status, duplicate = call(base, "POST", "/api/orders", order_body, token=customer,
                             headers={"Idempotency-Key": "replay-key-1"})
    check("duplicate key returns the same order", status == 200 and duplicate.get("id") == order_id
          and duplicate.get("duplicate") is True, str(duplicate)[:160])

    status, refused = call(base, "POST", f"/api/orders/{order_id}/status", {"status": "ACCEPTED"},
                           token=restaurant["token"])
    check("accept before payment is refused", status == 409, str(refused)[:160])

    body = json.dumps({"id": "evt_replay_1", "type": "payment.succeeded",
                       "data": {"order_id": order_id, "amount": 249}}).encode()
    _, header = sign(body)
    status, paid = call(base, "POST", "/api/payments/webhook", raw=body, headers={"X-Signature": header})
    check("signed webhook processed", status == 200 and paid.get("status") == "processed", str(paid)[:160])
    status, replay = call(base, "POST", "/api/payments/webhook", raw=body, headers={"X-Signature": header})
    check("replayed webhook is a duplicate", status == 200 and replay.get("status") == "duplicate", str(replay)[:160])

    forged_body = json.dumps({"id": "evt_replay_forged", "type": "payment.succeeded",
                              "data": {"order_id": order_id, "amount": 1}}).encode()
    _, forged_header = sign(forged_body, "not-the-secret")
    status, forged = call(base, "POST", "/api/payments/webhook", raw=forged_body,
                          headers={"X-Signature": forged_header})
    check("forged webhook rejected", status == 401, str(forged)[:160])

    status, accepted = call(base, "POST", f"/api/orders/{order_id}/status", {"status": "ACCEPTED"},
                            token=restaurant["token"])
    check("accepted after payment", status == 200 and accepted.get("status") == "ACCEPTED", str(accepted)[:160])
    status, illegal = call(base, "POST", f"/api/orders/{order_id}/status", {"status": "DELIVERED"},
                           token=restaurant["token"])
    check("illegal transition refused", status == 409, str(illegal)[:160])
    status, ready = call(base, "POST", f"/api/orders/{order_id}/status", {"status": "READY"},
                         token=restaurant["token"])
    check("order ready", status == 200 and ready.get("status") == "READY", str(ready)[:160])

    offsets = [(0.0006, 0.0004), (0.004, 0.003), (0.008, 0.006)]
    for index, rider in enumerate(riders):
        call(base, "POST", f"/api/riders/{rider['id']}/location",
             {"lat": NEAR["lat"] + offsets[index][0], "lng": NEAR["lng"] + offsets[index][1]},
             token=rider["token"])

    offer, offered_rider = None, None
    for _ in range(40):
        time.sleep(0.25)
        for rider in riders:
            status, offers = call(base, "GET", f"/api/riders/{rider['id']}/offers", token=rider["token"])
            if offers.get("offers"):
                offer, offered_rider = offers["offers"][0], rider
                break
        if offer:
            break
    check("nearest rider receives the offer", offer is not None,
          "no offer appeared within 10s")
    if offer:
        check("offer is for our order", offer["order_id"] == order_id, str(offer)[:120])
        status, accept = call(base, "POST", f"/api/riders/{offered_rider['id']}/offers/{offer['offer_id']}/accept",
                              token=offered_rider["token"])
        check("rider accepts", status == 200 and accept.get("accepted") is True, str(accept)[:160])
        status, again = call(base, "POST", f"/api/riders/{offered_rider['id']}/offers/{offer['offer_id']}/accept",
                             token=offered_rider["token"])
        check("second accept refused", status == 409, str(again)[:160])

    status, events = call(base, "GET", f"/api/orders/{order_id}/events", token=admin_token)
    check("timeline readable", status == 200 and len(events.get("events", [])) >= 3, str(events)[:160])

    status, answer = call(base, "POST", "/api/support/ask",
                          {"order_id": order_id, "question": "where is my order?"}, token=admin_token)
    check("support answers from data", status == 200 and answer.get("grounded") is True
          and order_id in answer.get("answer", ""), str(answer)[:200])
    status, missing = call(base, "POST", "/api/support/ask",
                           {"order_id": "ord_missing", "question": "where is my order?"}, token=admin_token)
    check("support refuses to invent", status == 200 and missing.get("grounded") is False, str(missing)[:200])

    status, riders_list = call(base, "GET", "/api/riders", token=admin_token)
    check("rider list readable", status == 200 and len(riders_list.get("riders", [])) >= 3, str(riders_list)[:120])

    failed = [name for name, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    if failed:
        print("failed:", ", ".join(failed))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
