"""Payment safety: idempotency, failures, lost responses, late payments and reconciliation."""
import time

import pytest

from backend import gateway_sim
from backend.config import settings
from backend.services import booking, payment
from backend.services.errors import AppError

from .conftest import db_rows
from .test_concurrency import run_parallel


def hold(world, n=0, seats=2):
    return booking.reserve(world.customers[n], world.show.id, world.seats[n * 3: n * 3 + seats])


def wait_for(predicate, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def test_successful_payment_confirms_booking_and_issues_one_ticket_per_seat(world):
    b = hold(world)
    out = payment.pay(world.customers[0], b["id"], "key-1", "CARD", card="4242424242424242")
    assert out["booking"]["status"] == "CONFIRMED"
    assert out["payment"]["status"] == "SUCCESS"
    tokens = [s["ticket"]["token"] for s in out["booking"]["seats"]]
    assert len(tokens) == 2 and len(set(tokens)) == 2 and all(len(t) >= 30 for t in tokens)
    assert db_rows("select count(*) from show_seats where status='BOOKED'")[0][0] == 2
    assert payment.find_discrepancies()["ok"]


def test_declined_card_keeps_hold_and_allows_retry(world):
    b = hold(world)
    out = payment.pay(world.customers[0], b["id"], "key-a", "CARD", card="4000000000000000")
    assert out["payment"]["status"] == "FAILED"
    assert out["booking"]["status"] == "PENDING"  # seats still held for another try
    assert db_rows("select count(*) from show_seats where status='LOCKED'")[0][0] == 2
    ok = payment.pay(world.customers[0], b["id"], "key-b", "CARD", card="4242424242424242")
    assert ok["booking"]["status"] == "CONFIRMED"


def test_double_click_with_same_idempotency_key_charges_once(world):
    b = hold(world)
    results = run_parallel([lambda: payment.pay(world.customers[0], b["id"], "same-key", "CARD", card="4242424242424242") for _ in range(10)])
    errors = [v for ok, v in results if not ok]
    assert not errors, [repr(e) for e in errors]
    assert db_rows("select count(*) from payments where booking_id=:b", b=b["id"])[0][0] == 1
    assert db_rows("select count(*) from tickets where booking_id=:b", b=b["id"])[0][0] == 2
    assert db_rows("select status from bookings where id=:b", b=b["id"])[0][0] == "CONFIRMED"
    assert len(gateway_sim._by_idem) >= 1


def test_two_different_keys_cannot_both_pay_one_booking(world):
    b = hold(world)
    results = run_parallel([lambda k=k: payment.pay(world.customers[0], b["id"], f"k-{k}", "CARD", card="4242424242424242") for k in range(6)])
    succeeded = [v for ok, v in results if ok]
    assert db_rows("select count(*) from payments where booking_id=:b and status in ('SUCCESS','REFUNDED')", b=b["id"])[0][0] == 1
    assert len(succeeded) >= 1
    assert db_rows("select count(*) from tickets where booking_id=:b", b=b["id"])[0][0] == 2
    assert payment.find_discrepancies()["ok"]


def test_missing_idempotency_key_is_rejected(world):
    b = hold(world)
    with pytest.raises(AppError) as e:
        payment.pay(world.customers[0], b["id"], "", "CARD", card="4242424242424242")
    assert e.value.code == "NO_IDEMPOTENCY_KEY"


def test_cannot_pay_someone_elses_booking(world):
    b = hold(world)
    with pytest.raises(AppError) as e:
        payment.pay(world.customers[1], b["id"], "x", "CARD", card="4242424242424242")
    assert e.value.code == "NOT_FOUND"


def test_lost_gateway_response_is_settled_by_webhook(world):
    """Money taken, our server never saw the reply. The webhook completes the booking."""
    b = hold(world)
    out = payment.pay(world.customers[0], b["id"], "lost-1", "CARD", scenario="timeout")
    assert out["processing"] is True
    assert out["booking"]["status"] == "PENDING"
    assert wait_for(lambda: db_rows("select status from bookings where id=:b", b=b["id"])[0][0] == "CONFIRMED")
    assert db_rows("select count(*) from tickets where booking_id=:b", b=b["id"])[0][0] == 2
    assert payment.find_discrepancies()["ok"]


def test_lost_response_and_lost_webhook_is_settled_by_reconciliation(world, monkeypatch):
    monkeypatch.setattr(gateway_sim, "_webhook_handler", None)  # the webhook never reaches us
    monkeypatch.setattr(settings, "PENDING_PAYMENT_RECONCILE_AFTER", 0)
    b = hold(world)
    out = payment.pay(world.customers[0], b["id"], "lost-2", "CARD", scenario="timeout")
    assert out["processing"] is True
    time.sleep(0.4)
    assert db_rows("select status from bookings where id=:b", b=b["id"])[0][0] == "PENDING"
    assert payment.find_discrepancies()["items"]["stuck_pending_payments"]

    result = payment.reconcile_pending()
    assert result["settled"] == 1
    assert db_rows("select status from bookings where id=:b", b=b["id"])[0][0] == "CONFIRMED"
    assert payment.find_discrepancies()["ok"]


def test_duplicate_webhook_is_idempotent(world):
    b = hold(world)
    out = payment.pay(world.customers[0], b["id"], "dup-1", "CARD", card="4242424242424242")
    record = gateway_sim.find_by_idempotency("dup-1")
    event = gateway_sim.build_event(record)
    time.sleep(0.5)  # let the gateway's own webhook arrive first
    results = run_parallel([lambda: payment.handle_event(event) for _ in range(8)])
    assert all(ok and v.get("duplicate") for ok, v in results)
    assert db_rows("select count(*) from tickets where booking_id=:b", b=b["id"])[0][0] == 2
    assert db_rows("select count(*) from payment_events")[0][0] == 1
    assert out["booking"]["status"] == "CONFIRMED"


def test_payment_after_hold_expired_is_refunded_not_ticketed(world, monkeypatch):
    """The nastiest case: card charged, but the 5 minutes ran out before we heard back."""
    monkeypatch.setattr(settings, "HOLD_SECONDS", 1)
    monkeypatch.setattr(settings, "GATEWAY_WEBHOOK_DELAY", 1.6)
    b = hold(world)
    out = payment.pay(world.customers[0], b["id"], "late-1", "CARD", scenario="timeout")
    assert out["processing"]
    assert wait_for(lambda: db_rows("select status from payments where booking_id=:b", b=b["id"])[0][0] == "REFUNDED", timeout=6)
    assert db_rows("select count(*) from tickets where booking_id=:b", b=b["id"])[0][0] == 0
    assert db_rows("select status from refunds")[0][0] in ("PENDING", "PROCESSED")
    assert db_rows("select count(*) from show_seats where status='BOOKED'")[0][0] == 0
    assert payment.find_discrepancies()["items"]["paid_but_not_confirmed"] == []


def test_cannot_start_payment_after_expiry(world, monkeypatch):
    monkeypatch.setattr(settings, "HOLD_SECONDS", 1)
    b = hold(world)
    time.sleep(1.3)
    with pytest.raises(AppError) as e:
        payment.pay(world.customers[0], b["id"], "too-late", "CARD", card="4242424242424242")
    assert e.value.code == "HOLD_EXPIRED"


def test_cancel_refunds_and_frees_seats_for_rebooking(world):
    b = hold(world)
    payment.pay(world.customers[0], b["id"], "c-1", "CARD", card="4242424242424242")
    out = booking.cancel_booking(world.customers[0], b["id"])
    assert out["status"] == "CANCELLED"
    assert db_rows("select status from payments where booking_id=:b", b=b["id"])[0][0] == "REFUNDED"
    assert db_rows("select status from refunds")[0][0] == "PROCESSED"
    assert db_rows("select count(*) from tickets where status='CANCELLED'")[0][0] == 2
    assert db_rows("select count(*) from show_seats where status <> 'AVAILABLE'")[0][0] == 0
    again = booking.reserve(world.customers[1], world.show.id, world.seats[0:2])
    p2 = payment.pay(world.customers[1], again["id"], "c-2", "CARD", card="4242424242424242")
    assert p2["booking"]["status"] == "CONFIRMED"
    assert payment.find_discrepancies()["ok"]


def test_cancellation_blocked_inside_cutoff_window(world):
    b = booking.reserve(world.customers[0], world.show_soon.id, world.seats2[:1])
    payment.pay(world.customers[0], b["id"], "soon-1", "CARD", card="4242424242424242")
    with pytest.raises(AppError) as e:
        booking.cancel_booking(world.customers[0], b["id"])
    assert e.value.code == "CANCEL_WINDOW_CLOSED"


def test_counter_sale_uses_same_inventory(world):
    online = booking.reserve(world.customers[0], world.show.id, [world.seats[0]])
    with pytest.raises(AppError) as e:
        booking.reserve(world.theatre_user, world.show.id, [world.seats[0]], channel="COUNTER")
    assert e.value.code == "SEATS_UNAVAILABLE"
    held = booking.reserve(world.theatre_user, world.show.id, [world.seats[1]], channel="COUNTER")
    sold = booking.confirm_counter_sale(world.theatre_user, held["id"])
    assert sold["status"] == "CONFIRMED" and sold["payments"][0]["method"] == "CASH"
    with pytest.raises(AppError) as e2:
        booking.reserve(world.other_theatre_user, world.show.id, [world.seats[4]], channel="COUNTER")
    assert e2.value.code == "FORBIDDEN"
    assert online["status"] == "PENDING"
