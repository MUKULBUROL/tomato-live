"""Behavioural tests against the brief's checklist.

Each test names the checklist item it defends, so the mapping is obvious in the
walkthrough.
"""
import hashlib
import hmac
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app import db, payments
from app.config import settings
from app.main import app


@pytest.fixture()
def client():
    from app.geo import rider_index

    with TestClient(app) as c:
        db.reset()
        rider_index.clear()
        yield c


def actors(client, riders=3, restaurants=1, customers=1, capacity=2):
    response = client.post("/api/eval/actors", json={
        "riders": riders, "restaurants": restaurants, "customers": customers,
        "near": {"lat": 12.9716, "lng": 77.5946}, "rider_capacity": capacity,
    })
    assert response.status_code == 200, response.text
    return response.json()


def ping(client, rider, lat=12.9716, lng=77.5946):
    response = client.post(
        f"/api/riders/{rider['id']}/location",
        json={"lat": lat, "lng": lng},
        headers={"Authorization": f"Bearer {rider['token']}"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def pay(client, order_id, amount=250.0, event_id=None, secret=None):
    body = json.dumps({
        "id": event_id or f"evt_{int(time.time()*1000)}_{order_id}",
        "type": "payment.succeeded",
        "data": {"order_id": order_id, "amount": amount},
    }).encode()
    signature = payments.sign(body, secret=secret)
    return client.post("/api/payments/webhook", content=body,
                       headers={"X-Signature": signature, "Content-Type": "application/json"})


def create_order(client, customer, restaurant_id, key, total=250.0):
    return client.post("/api/orders", json={
        "restaurant_id": restaurant_id, "total": total,
        "drop": {"lat": 12.9750, "lng": 77.6000},
    }, headers={"Authorization": f"Bearer {customer['token']}", "Idempotency-Key": key})


def set_status(client, order_id, status, token):
    return client.post(f"/api/orders/{order_id}/status", json={"status": status},
                       headers={"Authorization": f"Bearer {token}"})


def wait_for_offer(client, rider, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get(f"/api/riders/{rider['id']}/offers",
                              headers={"Authorization": f"Bearer {rider['token']}"})
        offers = response.json().get("offers", [])
        if offers:
            return offers[0]
        time.sleep(0.05)
    return None


def accept(client, rider, offer):
    return client.post(f"/api/riders/{rider['id']}/offers/{offer['offer_id']}/accept",
                       headers={"Authorization": f"Bearer {rider['token']}"})


# ---- API design and auth -------------------------------------------------
def test_roles_are_enforced(client):
    world = actors(client, riders=1, restaurants=1, customers=1)
    order = create_order(client, world["customers"][0], world["restaurants"][0]["id"], "k-auth")
    assert order.status_code == 201
    body = order.json()
    assert {"id", "status", "total"} <= set(body)
    # a rider token cannot read a customer's order
    peek = client.get(f"/api/orders/{body['id']}",
                      headers={"Authorization": f"Bearer {world['riders'][0]['token']}"})
    assert peek.status_code == 403


def test_missing_token_and_bad_token_are_401(client):
    assert client.get("/api/orders/anything").status_code == 401
    assert client.get("/api/orders/anything",
                      headers={"Authorization": "Bearer not-a-token"}).status_code == 401


def test_error_shape_is_consistent(client):
    world = actors(client, riders=0, restaurants=1, customers=1)
    response = client.post("/api/orders", json={"restaurant_id": "nope", "total": 10,
                                                "drop": {"lat": 12.9, "lng": 77.5}},
                           headers={"Authorization": f"Bearer {world['customers'][0]['token']}",
                                    "Idempotency-Key": "k-bad"})
    assert response.status_code == 422
    assert set(response.json()["error"]) == {"code", "message"}


# ---- state machine and idempotency --------------------------------------
def test_order_creation_is_idempotent(client):
    world = actors(client)
    customer = world["customers"][0]
    restaurant_id = world["restaurants"][0]["id"]
    first = create_order(client, customer, restaurant_id, "same-key")
    second = create_order(client, customer, restaurant_id, "same-key")
    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["duplicate"] is True


def test_illegal_transition_is_rejected(client):
    world = actors(client)
    customer, restaurant = world["customers"][0], world["restaurants"][0]
    order = create_order(client, customer, restaurant["id"], "k-state").json()
    pay(client, order["id"])
    assert set_status(client, order["id"], "DELIVERED", restaurant["token"]).status_code == 409
    assert set_status(client, order["id"], "READY", restaurant["token"]).status_code == 409


def test_order_cannot_be_accepted_before_payment(client):
    world = actors(client)
    customer, restaurant = world["customers"][0], world["restaurants"][0]
    order = create_order(client, customer, restaurant["id"], "k-pay").json()
    assert set_status(client, order["id"], "ACCEPTED", restaurant["token"]).status_code == 409
    pay(client, order["id"])
    assert set_status(client, order["id"], "ACCEPTED", restaurant["token"]).status_code == 200


# ---- payment webhook -----------------------------------------------------
def test_forged_webhook_is_rejected(client):
    world = actors(client)
    order = create_order(client, world["customers"][0], world["restaurants"][0]["id"], "k-forge").json()
    response = pay(client, order["id"], secret="not-the-secret")
    assert response.status_code == 401
    assert client.get(f"/api/orders/{order['id']}",
                      headers={"Authorization": f"Bearer {world['customers'][0]['token']}"}
                      ).json()["payment_status"] == "pending"


def test_replayed_webhook_is_processed_once(client):
    world = actors(client)
    order = create_order(client, world["customers"][0], world["restaurants"][0]["id"], "k-replay").json()
    first = pay(client, order["id"], event_id="evt_fixed_1")
    second = pay(client, order["id"], event_id="evt_fixed_1")
    assert first.json()["status"] == "processed"
    assert second.json()["status"] == "duplicate"


def test_stale_signature_is_rejected(client):
    world = actors(client)
    order = create_order(client, world["customers"][0], world["restaurants"][0]["id"], "k-stale").json()
    body = json.dumps({"id": "evt_old", "type": "payment.succeeded",
                       "data": {"order_id": order["id"], "amount": 10}}).encode()
    header = payments.sign(body, timestamp=int(time.time()) - 3600)
    response = client.post("/api/payments/webhook", content=body, headers={"X-Signature": header})
    assert response.status_code == 401


# ---- dispatch ------------------------------------------------------------
def test_ready_order_is_offered_to_nearest_rider(client):
    world = actors(client, riders=2)
    customer, restaurant = world["customers"][0], world["restaurants"][0]
    near_rider, far_rider = world["riders"]
    ping(client, near_rider, 12.9717, 77.5947)
    ping(client, far_rider, 12.9900, 77.6100)
    order = create_order(client, customer, restaurant["id"], "k-dispatch").json()
    pay(client, order["id"])
    set_status(client, order["id"], "ACCEPTED", restaurant["token"])
    set_status(client, order["id"], "READY", restaurant["token"])
    offer = wait_for_offer(client, near_rider)
    assert offer is not None, "the nearest rider should get the offer"
    assert offer["order_id"] == order["id"]


def test_offer_expires_and_moves_to_the_next_rider(client):
    settings.offer_timeout_s = 0.4
    try:
        world = actors(client, riders=2)
        customer, restaurant = world["customers"][0], world["restaurants"][0]
        first, second = world["riders"]
        ping(client, first, 12.9717, 77.5947)
        ping(client, second, 12.9750, 77.5980)
        order = create_order(client, customer, restaurant["id"], "k-expire").json()
        pay(client, order["id"])
        set_status(client, order["id"], "ACCEPTED", restaurant["token"])
        set_status(client, order["id"], "READY", restaurant["token"])
        first_offer = wait_for_offer(client, first)
        assert first_offer is not None
        # never accept: the offer should expire and the order move on
        second_offer = wait_for_offer(client, second, timeout=3.0)
        assert second_offer is not None
        assert second_offer["order_id"] == order["id"]
        late = accept(client, first, first_offer)
        assert late.status_code == 409
        assert late.json()["error"]["message"] == "offer_expired"
    finally:
        settings.offer_timeout_s = 2.0


def test_accepting_assigns_the_order_and_counts_capacity(client):
    world = actors(client, riders=1, capacity=1)
    customer, restaurant = world["customers"][0], world["restaurants"][0]
    rider = world["riders"][0]
    ping(client, rider)
    first = create_order(client, customer, restaurant["id"], "k-cap-1").json()
    pay(client, first["id"])
    set_status(client, first["id"], "ACCEPTED", restaurant["token"])
    set_status(client, first["id"], "READY", restaurant["token"])
    offer = wait_for_offer(client, rider)
    assert accept(client, rider, offer).status_code == 200
    assert client.get(f"/api/orders/{first['id']}",
                      headers={"Authorization": f"Bearer {customer['token']}"}
                      ).json()["rider_id"] == rider["id"]

    # a second order must not go to a rider already at capacity
    second = create_order(client, customer, restaurant["id"], "k-cap-2").json()
    pay(client, second["id"])
    set_status(client, second["id"], "ACCEPTED", restaurant["token"])
    set_status(client, second["id"], "READY", restaurant["token"])
    assert wait_for_offer(client, rider, timeout=1.5) is None


def test_two_accepts_of_the_same_offer_assign_one_rider(client):
    world = actors(client, riders=2, capacity=2)
    customer, restaurant = world["customers"][0], world["restaurants"][0]
    rider = world["riders"][0]
    ping(client, rider)
    ping(client, world["riders"][1], 12.9800, 77.6000)
    order = create_order(client, customer, restaurant["id"], "k-race").json()
    pay(client, order["id"])
    set_status(client, order["id"], "ACCEPTED", restaurant["token"])
    set_status(client, order["id"], "READY", restaurant["token"])
    offer = wait_for_offer(client, rider)
    results = []

    def hit():
        results.append(accept(client, rider, offer).status_code)

    threads = [threading.Thread(target=hit) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(200) == 1
    assert all(code in (200, 409) for code in results)


def test_dispatch_race_never_double_assigns_or_overfills(client):
    """G1: many orders, many riders, all at once."""
    settings.offer_timeout_s = 5.0
    world = actors(client, riders=12, restaurants=1, customers=1, capacity=2)
    customer, restaurant = world["customers"][0], world["restaurants"][0]
    for rider in world["riders"]:
        ping(client, rider, 12.9716 + (hash(rider["id"]) % 50) / 10000, 77.5946)

    order_ids = []
    for index in range(20):
        order = create_order(client, customer, restaurant["id"], f"k-race-{index}").json()
        pay(client, order["id"])
        set_status(client, order["id"], "ACCEPTED", restaurant["token"])
        order_ids.append(order["id"])
    for order_id in order_ids:
        set_status(client, order_id, "READY", restaurant["token"])

    # riders accept everything they are offered
    deadline = time.time() + 8
    accepted = 0
    while time.time() < deadline:
        for rider in world["riders"]:
            for offer in client.get(f"/api/riders/{rider['id']}/offers",
                                    headers={"Authorization": f"Bearer {rider['token']}"}
                                    ).json().get("offers", []):
                if accept(client, rider, offer).status_code == 200:
                    accepted += 1
        time.sleep(0.05)

    rows = db.query("SELECT rider_id, COUNT(*) AS n FROM orders WHERE rider_id IS NOT NULL"
                    " AND status IN ('READY','PICKED_UP') GROUP BY rider_id")
    assert all(row["n"] <= 2 for row in rows), [dict(r) for r in rows]
    assigned = db.query("SELECT id, rider_id FROM orders WHERE rider_id IS NOT NULL")
    assert len({row["id"] for row in assigned}) == len(assigned)
    assert accepted > 0


# ---- tracking and ETA ----------------------------------------------------
def test_tracking_stream_sends_a_snapshot_and_an_eta(client):
    world = actors(client, riders=1)
    customer, restaurant = world["customers"][0], world["restaurants"][0]
    rider = world["riders"][0]
    ping(client, rider)
    order = create_order(client, customer, restaurant["id"], "k-track").json()
    pay(client, order["id"])
    set_status(client, order["id"], "ACCEPTED", restaurant["token"])
    set_status(client, order["id"], "READY", restaurant["token"])
    offer = wait_for_offer(client, rider)
    accept(client, rider, offer)

    settings.sse_idle_close_s = 2.0
    try:
        with client.stream("GET", f"/api/orders/{order['id']}/track?token={customer['token']}") as stream:
            assert stream.status_code == 200
            buffer = ""
            for chunk in stream.iter_text():
                buffer += chunk
    finally:
        settings.sse_idle_close_s = 900.0
    assert "event: snapshot" in buffer
    assert "event: eta" in buffer
    assert "eta_seconds" in buffer


def test_riders_go_offline_after_sixty_silent_seconds(client):
    world = actors(client, riders=1)
    rider = world["riders"][0]
    ping(client, rider)
    db.execute("UPDATE riders SET last_ping = ? WHERE id = ?", (time.time() - 61, rider["id"]))
    customer, restaurant = world["customers"][0], world["restaurants"][0]
    order = create_order(client, customer, restaurant["id"], "k-offline").json()
    pay(client, order["id"])
    set_status(client, order["id"], "ACCEPTED", restaurant["token"])
    set_status(client, order["id"], "READY", restaurant["token"])
    assert wait_for_offer(client, rider, timeout=1.5) is None


# ---- AI support ----------------------------------------------------------
def test_support_answers_from_order_data_and_never_invents(client):
    world = actors(client)
    customer, restaurant = world["customers"][0], world["restaurants"][0]
    order = create_order(client, customer, restaurant["id"], "k-support").json()
    answer = client.post("/api/support/ask",
                         json={"order_id": order["id"], "question": "where is my order?"},
                         headers={"Authorization": f"Bearer {customer['token']}"}).json()
    assert answer["grounded"] is True
    assert order["id"] in answer["answer"]
    assert "get_order" in answer["tools_used"]

    missing = client.post("/api/support/ask",
                          json={"order_id": "ord_missing", "question": "where is my order?"},
                          headers={"Authorization": f"Bearer {customer['token']}"}).json()
    assert missing["grounded"] is False
    assert "cannot find" in missing["answer"]


def test_support_classifies_delay_for_ops(client):
    world = actors(client, riders=0)
    customer, restaurant = world["customers"][0], world["restaurants"][0]
    order = create_order(client, customer, restaurant["id"], "k-delay").json()
    pay(client, order["id"])
    set_status(client, order["id"], "ACCEPTED", restaurant["token"])
    set_status(client, order["id"], "READY", restaurant["token"])
    time.sleep(0.2)
    result = client.post("/api/support/classify-delay", json={"order_id": order["id"]},
                         headers={"Authorization": f"Bearer {customer['token']}"}).json()
    assert result["found"] is True
    assert result["reason"] in {"no_rider_available", "on_time", "no_events"}


def test_login_is_rate_limited(client):
    from app import main as main_module

    main_module.login_limiter.reset()
    main_module.login_limiter.limit = 3
    try:
        codes = [client.post("/api/auth/login", json={"role": "customer"}).status_code for _ in range(5)]
    finally:
        main_module.login_limiter.limit = settings.login_per_min
        main_module.login_limiter.reset()
    assert codes[:3] == [200, 200, 200]
    assert codes[3] == 429
    assert codes[4] == 429


def test_two_waiting_orders_do_not_stack_offers_on_one_rider(client):
    """The nearest rider takes one offer at a time; the second order must ask
    somebody else instead of piling a second offer on the same phone."""
    world = actors(client, riders=2)
    customer, restaurant = world["customers"][0], world["restaurants"][0]
    near_rider, other = world["riders"]
    ping(client, near_rider, 12.9717, 77.5947)
    ping(client, other, 12.9760, 77.5990)

    orders = []
    for index in range(2):
        order = create_order(client, customer, restaurant["id"], f"k-fanout-{index}").json()
        pay(client, order["id"])
        set_status(client, order["id"], "ACCEPTED", restaurant["token"])
        orders.append(order["id"])
    for order_id in orders:
        set_status(client, order_id, "READY", restaurant["token"])

    time.sleep(0.6)
    first = wait_for_offer(client, near_rider, timeout=2.0)
    second = wait_for_offer(client, other, timeout=2.0)
    assert first is not None
    assert second is not None
    assert first["order_id"] != second["order_id"]


# ---- console support endpoints ------------------------------------------
def test_order_list_is_scoped_by_role(client):
    world = actors(client, riders=1)
    customer = world["customers"][0]
    order = create_order(client, customer, world["restaurants"][0]["id"], "k-list").json()
    admin_login = client.post("/api/auth/login", json={"role": "admin"}).json()

    mine = client.get("/api/orders", headers={"Authorization": f"Bearer {customer['token']}"}).json()
    assert [o["id"] for o in mine["orders"]] == [order["id"]]

    city = client.get("/api/orders", headers={"Authorization": f"Bearer {admin_login['token']}"}).json()
    assert order["id"] in [o["id"] for o in city["orders"]]

    rider_view = client.get("/api/orders",
                            headers={"Authorization": f"Bearer {world['riders'][0]['token']}"}).json()
    assert rider_view["orders"] == []


def test_rider_list_reports_position_and_load(client):
    world = actors(client, riders=2)
    admin_login = client.post("/api/auth/login", json={"role": "admin"}).json()
    ping(client, world["riders"][0])
    body = client.get("/api/riders", headers={"Authorization": f"Bearer {admin_login['token']}"}).json()
    assert len(body["riders"]) == 2
    first = next(r for r in body["riders"] if r["id"] == world["riders"][0]["id"])
    assert first["status"] == "online"
    assert first["active_orders"] == 0
    assert first["capacity"] == 2


def test_order_events_endpoint_returns_the_timeline(client):
    world = actors(client)
    customer, restaurant = world["customers"][0], world["restaurants"][0]
    order = create_order(client, customer, restaurant["id"], "k-events").json()
    pay(client, order["id"])
    set_status(client, order["id"], "ACCEPTED", restaurant["token"])
    body = client.get(f"/api/orders/{order['id']}/events",
                      headers={"Authorization": f"Bearer {customer['token']}"}).json()
    assert [e["status"] for e in body["events"]] == ["PLACED", "ACCEPTED"]


def test_console_is_served_at_root(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "Tomato Live" in page.text
    assert "app.js" in page.text
    assert client.get("/app.js").status_code == 200
    assert client.get("/styles.css").status_code == 200


# ---- regression tests for hardening fixes --------------------------------
def test_eval_reset_clears_rider_index(client):
    from app.geo import rider_index

    actors(client, riders=3)
    assert rider_index.size() == 3
    response = client.post("/api/eval/reset")
    assert response.status_code == 200
    assert rider_index.size() == 0


def test_rider_index_rebuilds_on_boot(client):
    from app.geo import rider_index
    from app.main import _rebuild_rider_index

    world = actors(client, riders=2)
    ping(client, world["riders"][0], 12.9720, 77.5950)
    rider_index.clear()
    assert rider_index.size() == 0
    _rebuild_rider_index()
    assert rider_index.size() == 2
    assert rider_index.position(world["riders"][0]["id"])[:2] == (12.9720, 77.5950)


def test_concurrent_webhook_replay_returns_duplicate(client):
    world = actors(client)
    order = create_order(client, world["customers"][0], world["restaurants"][0]["id"], "k-wh-race").json()
    body = json.dumps({
        "id": "evt_parallel_1",
        "type": "payment.succeeded",
        "data": {"order_id": order["id"], "amount": order["total"]},
    }).encode()
    header = payments.sign(body)
    statuses = []
    outcomes = []

    def send():
        resp = client.post("/api/payments/webhook", content=body,
                           headers={"X-Signature": header, "Content-Type": "application/json"})
        statuses.append(resp.status_code)
        outcomes.append(resp.json().get("status"))

    threads = [threading.Thread(target=send) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert all(code == 200 for code in statuses), statuses
    assert outcomes.count("processed") == 1, outcomes
    assert outcomes.count("duplicate") == 3, outcomes


def test_idempotency_key_is_scoped_per_customer(client):
    world = actors(client, riders=0, restaurants=1, customers=2)
    rest_id = world["restaurants"][0]["id"]
    c1, c2 = world["customers"]
    first = create_order(client, c1, rest_id, "shared-key")
    second = create_order(client, c2, rest_id, "shared-key")
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] != second.json()["id"]


def test_admin_can_cancel_ready_order_but_customer_cannot(client):
    world = actors(client, riders=0)
    customer, restaurant = world["customers"][0], world["restaurants"][0]
    admin_token = client.post("/api/auth/login", json={"role": "admin"}).json()["token"]
    order = create_order(client, customer, restaurant["id"], "k-admin-cancel").json()
    pay(client, order["id"])
    set_status(client, order["id"], "ACCEPTED", restaurant["token"])
    set_status(client, order["id"], "READY", restaurant["token"])
    assert set_status(client, order["id"], "CANCELLED", customer["token"]).status_code == 403
    assert set_status(client, order["id"], "CANCELLED", admin_token).status_code == 200


def test_validation_error_uses_consistent_envelope(client):
    world = actors(client, riders=0)
    response = client.post(
        "/api/orders",
        json={"restaurant_id": "res_1", "total": -5, "drop": {"lat": 12.9, "lng": 77.5}},
        headers={"Authorization": f"Bearer {world['customers'][0]['token']}", "Idempotency-Key": "k-neg"},
    )
    assert response.status_code == 422
    assert set(response.json()["error"]) == {"code", "message"}


def test_malformed_jwt_payload_returns_401(client):
    import base64

    header = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode().rstrip("=")
    payload = base64.urlsafe_b64encode(b"not-json").decode().rstrip("=")
    signing_input = f"{header}.{payload}"
    sig = base64.urlsafe_b64encode(
        hmac.new(settings.jwt_secret.encode(), signing_input.encode(), hashlib.sha256).digest()
    ).decode().rstrip("=")
    bad_token = f"{signing_input}.{sig}"
    resp = client.get("/api/orders/ord_1", headers={"Authorization": f"Bearer {bad_token}"})
    assert resp.status_code == 401
    assert set(resp.json()["error"]) == {"code", "message"}


def test_classify_delay_is_authorised(client):
    world = actors(client, riders=0, customers=2)
    c1, c2 = world["customers"]
    order = create_order(client, c1, world["restaurants"][0]["id"], "k-delay-auth").json()
    denied = client.post(
        "/api/support/classify-delay",
        json={"order_id": order["id"]},
        headers={"Authorization": f"Bearer {c2['token']}"},
    )
    assert denied.status_code == 403
    allowed = client.post(
        "/api/support/classify-delay",
        json={"order_id": order["id"]},
        headers={"Authorization": f"Bearer {c1['token']}"},
    )
    assert allowed.status_code == 200


def test_openapi_has_request_schemas(client):
    spec = client.get("/openapi.json").json()
    assert "CreateOrderRequest" in spec["components"]["schemas"]
    assert "EvalActorsRequest" in spec["components"]["schemas"]
    assert "LatLng" in spec["components"]["schemas"]
