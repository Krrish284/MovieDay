"""HTTP + WebSocket layer, exercised through the real FastAPI app."""
import pytest
from fastapi.testclient import TestClient

from backend import realtime
from backend.main import app
from backend.models import User
from backend.security import create_token, hash_password
from backend.database import session_scope
from backend.redis_client import get_redis


@pytest.fixture
def client(world):
    with TestClient(app) as c:
        yield c


def auth(user):
    return {"Authorization": f"Bearer {create_token(user)}"}


def test_register_login_and_roles(client, world):
    r = client.post("/api/auth/register", json={"name": "Asha Rao", "email": "Asha@Example.com", "password": "supersecret1"})
    assert r.status_code == 200 and r.json()["user"]["role"] == "customer"
    assert client.post("/api/auth/register", json={"name": "Asha Rao", "email": "asha@example.com", "password": "supersecret1"}).status_code == 409
    login = client.post("/api/auth/login", json={"email": "asha@example.com", "password": "supersecret1"})
    assert login.status_code == 200
    bad = client.post("/api/auth/login", json={"email": "asha@example.com", "password": "wrong-password"})
    assert bad.status_code == 401 and bad.json()["code"] == "BAD_CREDENTIALS"
    token = login.json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/admin/stats", headers=h).status_code == 403  # customer cannot see admin data
    assert client.get("/api/admin/stats").status_code == 401
    assert client.get("/api/admin/stats", headers=auth(world.admin)).status_code == 200
    assert client.post("/api/checker/scan", json={"token": "abcdef"}, headers=h).status_code == 403


def test_password_is_hashed_in_database(client, world):
    client.post("/api/auth/register", json={"name": "Hash Check", "email": "hash@example.com", "password": "plaintext-pass"})
    with session_scope() as s:
        stored = s.query(User).filter_by(email="hash@example.com").one().password_hash
    assert "plaintext-pass" not in stored and stored.startswith("$2")


def test_full_booking_flow_over_http(client, world):
    show_id = world.show.id
    seats = client.get(f"/api/shows/{show_id}").json()["seats"]
    assert len(seats) == 18 and all(s["status"] == "AVAILABLE" for s in seats)
    ids = [seats[0]["id"], seats[1]["id"]]
    a, b = auth(world.customers[0]), auth(world.customers[1])

    held = client.post("/api/bookings", json={"show_id": show_id, "seat_ids": ids}, headers=a)
    assert held.status_code == 201 and held.json()["hold_seconds"] == 300
    clash = client.post("/api/bookings", json={"show_id": show_id, "seat_ids": ids[:1]}, headers=b)
    assert clash.status_code == 409 and clash.json()["code"] == "SEATS_UNAVAILABLE"
    assert {s["id"]: s["status"] for s in client.get(f"/api/shows/{show_id}").json()["seats"]}[ids[0]] == "LOCKED"

    bid = held.json()["id"]
    assert client.post(f"/api/bookings/{bid}/pay", json={"method": "CARD"}, headers=a).status_code == 400  # no Idempotency-Key
    assert client.post(f"/api/bookings/{bid}/pay", json={"method": "CARD"}, headers={**b, "Idempotency-Key": "x"}).status_code == 404
    paid = client.post(f"/api/bookings/{bid}/pay", json={"method": "CARD", "card_number": "4242424242424242"}, headers={**a, "Idempotency-Key": "http-1"})
    assert paid.status_code == 200 and paid.json()["booking"]["status"] == "CONFIRMED"
    again = client.post(f"/api/bookings/{bid}/pay", json={"method": "CARD", "card_number": "4242424242424242"}, headers={**a, "Idempotency-Key": "http-1"})
    assert again.status_code == 200 and again.json()["payment"]["id"] == paid.json()["payment"]["id"]

    token = paid.json()["booking"]["seats"][0]["ticket"]["token"]
    qr = client.get(f"/api/tickets/qr/{token}.png")
    assert qr.status_code == 200 and qr.content[:4] == b"\x89PNG"
    mine = client.get("/api/bookings", headers=a).json()
    assert mine[0]["status"] == "CONFIRMED" and client.get("/api/bookings", headers=b).json() == []
    assert client.get(f"/api/bookings/{bid}", headers=b).status_code == 404  # privacy: cannot read other people's bookings

    movies = client.get("/api/movies").json()
    assert movies[0]["tickets_sold"] == 2 and movies[0]["state"] == "NOW_SHOWING"


def test_validation_errors_are_clean(client, world):
    r = client.post("/api/bookings", json={"show_id": world.show.id, "seat_ids": []}, headers=auth(world.customers[0]))
    assert r.status_code == 422 and r.json()["code"] == "VALIDATION"
    r = client.post("/api/auth/register", json={"name": "A", "email": "nope", "password": "x"})
    assert r.status_code == 422


def test_staff_flow_create_show_counter_sale_and_scan(client, world):
    from datetime import timedelta

    start = (world.show.end_time + timedelta(hours=2)).isoformat()
    created = client.post(
        "/api/theatre/shows",
        json={"movie_id": world.movie.id, "screen_id": world.screen1.id, "start_time": start, "prices": {"STANDARD": 220}},
        headers=auth(world.theatre_user),
    )
    assert created.status_code == 201
    overlap = client.post(
        "/api/theatre/shows",
        json={"movie_id": world.movie.id, "screen_id": world.screen1.id, "start_time": start, "prices": {}},
        headers=auth(world.theatre_user),
    )
    assert overlap.status_code == 409 and overlap.json()["code"] == "SCREEN_BUSY"

    seat = client.get(f"/api/shows/{world.show_soon.id}").json()["seats"][0]["id"]
    sale = client.post("/api/theatre/counter-booking", json={"show_id": world.show_soon.id, "seat_ids": [seat]}, headers=auth(world.theatre_user))
    assert sale.status_code == 201 and sale.json()["status"] == "CONFIRMED"
    token = sale.json()["seats"][0]["ticket"]["token"]
    ok = client.post("/api/checker/scan", json={"token": token}, headers=auth(world.checker))
    assert ok.status_code == 200 and ok.json()["valid"] is True
    again = client.post("/api/checker/scan", json={"token": token}, headers=auth(world.checker))
    assert again.status_code == 409 and again.json()["code"] == "ALREADY_USED"

    dash = client.get("/api/theatre/dashboard", headers=auth(world.theatre_user)).json()
    assert dash["theatre"]["name"] == "Alpha" and any(s["booked"] == 1 for s in dash["shows"])
    assert client.get("/api/theatre/dashboard", headers=auth(world.checker)).status_code == 403


def test_admin_tools(client, world):
    h = auth(world.admin)
    assert client.get("/api/admin/discrepancies", headers=h).json()["ok"] is True
    assert client.get("/api/admin/health", headers=h).json()["database"] is True
    assert "note" in client.get("/api/admin/analytics", headers=h).json()
    assert isinstance(client.get("/api/admin/audit", headers=h).json(), list)
    cust = auth(world.customers[0])
    sr = client.post("/api/support", json={"subject": "Refund question", "message": "Where is my money?"}, headers=cust)
    assert sr.status_code == 201
    assert client.get("/api/admin/support", headers=h).json()[0]["status"] == "OPEN"
    assert client.post(f"/api/admin/support/{sr.json()['id']}/resolve", json={"resolution": "Refunded"}, headers=h).status_code == 200


def test_webhook_signature_is_verified(client, world):
    import json

    from backend import gateway_sim

    body = json.dumps({"event_id": "evt_x", "payment_id": 999999, "status": "SUCCESS", "gateway_ref": "gw"}).encode()
    assert client.post("/api/payments/webhook", content=body, headers={"X-Signature": "forged"}).status_code == 401
    ok = client.post("/api/payments/webhook", content=body, headers={"X-Signature": gateway_sim.sign(body)})
    assert ok.status_code == 200 and ok.json() == {"ignored": True}


@pytest.mark.parametrize("through_redis", [True, False])
def test_websocket_pushes_live_seat_updates(client, world, monkeypatch, through_redis):
    if through_redis:
        if get_redis() is None:
            pytest.skip("Redis is not running")
    else:
        monkeypatch.setattr(realtime, "get_redis", lambda: None)  # force direct in-process delivery
    show_id = world.show.id
    seat = world.seats[3]
    with client.websocket_connect(f"/ws/shows/{show_id}") as ws:
        assert ws.receive_json()["type"] == "hello"
        r = client.post("/api/bookings", json={"show_id": show_id, "seat_ids": [seat]}, headers=auth(world.customers[0]))
        assert r.status_code == 201
        msg = ws.receive_json()
        assert msg == {"type": "seat_update", "show_id": show_id, "seats": [{"seat_id": seat, "status": "LOCKED"}]}
        client.post(
            f"/api/bookings/{r.json()['id']}/pay",
            json={"method": "CARD", "card_number": "4242424242424242"},
            headers={**auth(world.customers[0]), "Idempotency-Key": f"ws-{through_redis}"},
        )
        assert ws.receive_json()["seats"][0]["status"] == "BOOKED"
