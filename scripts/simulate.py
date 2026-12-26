"""Load simulator: 100 moving riders, 200 orders.

Creates the actors through the eval hook, then drives the whole flow the way a
city would: orders arrive, payments land, restaurants accept, riders move and
accept what they are offered.

    python3 scripts/simulate.py --base http://localhost:8000 --orders 200 --riders 100
"""
import argparse
import hashlib
import hmac
import json
import math
import random
import threading
import time
import urllib.error
import urllib.request


def call(base, method, path, body=None, token=None, extra_headers=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    for key, value in (extra_headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read()
            return response.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, (json.loads(raw) if raw else {})


def webhook(base, order_id, amount, secret="whsec_aiopen_r2_test"):
    body = json.dumps({"id": f"evt_sim_{order_id}", "type": "payment.succeeded",
                       "data": {"order_id": order_id, "amount": amount}}).encode()
    timestamp = int(time.time())
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    request = urllib.request.Request(base + "/api/payments/webhook", data=body, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("X-Signature", f"t={timestamp},v1={digest}")
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:8000")
    parser.add_argument("--orders", type=int, default=200)
    parser.add_argument("--riders", type=int, default=100)
    parser.add_argument("--minutes", type=float, default=2.0)
    parser.add_argument("--order-gap", type=float, default=0.3)
    parser.add_argument("--tail", type=float, default=0.0)
    args = parser.parse_args()

    lat, lng = 12.9716, 77.5946
    status, world = call(args.base, "POST", "/api/eval/actors", {
        "riders": args.riders, "restaurants": 5, "customers": 40,
        "near": {"lat": lat, "lng": lng}, "rider_capacity": 2,
    })
    assert status == 200, world
    print(f"actors: {len(world['riders'])} riders, {len(world['restaurants'])} restaurants")

    stop = threading.Event()

    def rider_loop(rider):
        angle = random.random() * 2 * math.pi
        radius = 0.002 + random.random() * 0.008
        while not stop.is_set():
            angle += random.uniform(-0.3, 0.3)
            call(args.base, "POST", f"/api/riders/{rider['id']}/location",
                 {"lat": lat + radius * math.sin(angle), "lng": lng + radius * math.cos(angle)},
                 token=rider["token"])
            _, offers = call(args.base, "GET", f"/api/riders/{rider['id']}/offers", token=rider["token"])
            for offer in offers.get("offers", []):
                call(args.base, "POST",
                     f"/api/riders/{rider['id']}/offers/{offer['offer_id']}/accept",
                     {}, token=rider["token"])
            time.sleep(5)

    threads = [threading.Thread(target=rider_loop, args=(r,), daemon=True) for r in world["riders"]]
    for thread in threads:
        thread.start()

    deadline = time.time() + args.minutes * 60
    created = 0
    index = 0
    while index < args.orders and time.time() < deadline:
        customer = world["customers"][index % len(world["customers"])]
        restaurant = world["restaurants"][index % len(world["restaurants"])]
        status, order = call(args.base, "POST", "/api/orders", {
            "restaurant_id": restaurant["id"], "total": 150 + (index % 7) * 25,
            "drop": {"lat": lat + random.uniform(-0.01, 0.01), "lng": lng + random.uniform(-0.01, 0.01)},
        }, token=customer["token"], extra_headers={"Idempotency-Key": f"sim-{index}"})
        if status not in (200, 201):
            index += 1
            continue
        created += 1
        webhook(args.base, order["id"], order["total"])
        call(args.base, "POST", f"/api/orders/{order['id']}/status", {"status": "ACCEPTED"},
             token=restaurant["token"])
        call(args.base, "POST", f"/api/orders/{order['id']}/status", {"status": "READY"},
             token=restaurant["token"])
        index += 1
        time.sleep(args.order_gap)

    print(f"orders created: {created}")
    time.sleep(args.tail if args.tail else min(30, max(5, args.minutes * 30)))
    stop.set()
    status, health = call(args.base, "GET", "/healthz")
    print("health:", health)


if __name__ == "__main__":
    main()
