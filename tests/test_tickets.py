"""Ticket validation at the door."""
import pytest

from backend.services import booking, payment, tickets
from backend.services.errors import AppError

from .conftest import db_rows
from .test_concurrency import run_parallel


def confirmed_ticket(world, show, seats, user_idx=0):
    b = booking.reserve(world.customers[user_idx], show.id, seats)
    out = payment.pay(world.customers[user_idx], b["id"], f"tk-{user_idx}-{show.id}-{seats[0]}", "CARD", card="4242424242424242")
    return [s["ticket"]["token"] for s in out["booking"]["seats"]]


def test_valid_ticket_admits_once_then_denies(world):
    (token,) = confirmed_ticket(world, world.show_soon, world.seats2[:1])
    ok = tickets.scan(world.checker, token)
    assert ok["valid"] and ok["ticket"]["seat"] == "A1"
    with pytest.raises(AppError) as e:
        tickets.scan(world.checker, token)
    assert e.value.code == "ALREADY_USED"


def test_two_gate_staff_scanning_same_qr_simultaneously_only_one_gets_in(world):
    (token,) = confirmed_ticket(world, world.show_soon, world.seats2[:1])
    results = run_parallel([lambda: tickets.scan(world.checker, token) for _ in range(25)])
    admitted = [v for ok, v in results if ok]
    denied = [v for ok, v in results if not ok]
    assert len(admitted) == 1
    assert len(denied) == 24 and all(isinstance(e, AppError) and e.code == "ALREADY_USED" for e in denied)
    assert db_rows("select count(*) from tickets where status='USED'")[0][0] == 1


def test_wrong_theatre_unknown_and_early_tickets(world):
    (token,) = confirmed_ticket(world, world.show_soon, world.seats2[:1])
    with pytest.raises(AppError) as e:
        tickets.scan(world.other_checker, token)
    assert e.value.code == "WRONG_THEATRE"
    with pytest.raises(AppError) as e:
        tickets.scan(world.checker, "not-a-real-token")
    assert e.value.code == "TICKET_NOT_FOUND"
    (early,) = confirmed_ticket(world, world.show, world.seats[:1], user_idx=1)  # show is 5 hours away
    with pytest.raises(AppError) as e:
        tickets.scan(world.checker, early)
    assert e.value.code == "TOO_EARLY"


def test_cancelled_ticket_cannot_enter(world):
    b = booking.reserve(world.customers[0], world.show.id, world.seats[:1])
    out = payment.pay(world.customers[0], b["id"], "cx-1", "CARD", card="4242424242424242")
    token = out["booking"]["seats"][0]["ticket"]["token"]
    booking.cancel_booking(world.customers[0], b["id"])
    with pytest.raises(AppError) as e:
        tickets.scan(world.checker, token)
    assert e.value.code == "TICKET_CANCELLED"


def test_qr_png_is_a_real_png():
    png = tickets.qr_png("abc123")
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 200
