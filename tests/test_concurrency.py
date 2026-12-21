"""The headline guarantee: no seat is ever sold twice, however many people click at once.

Every test runs three times: with Redis locks, with in-memory locks, and with NO fast-path
locks at all - the last proves the database alone is a sufficient final guard.
"""
import random
import threading
import time

from backend.config import settings
from backend.services import booking
from backend.services.errors import AppError

from .conftest import db_rows


def run_parallel(jobs):
    """Run callables simultaneously (released together by a barrier). Returns [(ok, value)]."""
    barrier = threading.Barrier(len(jobs))
    results = [None] * len(jobs)

    def runner(i, fn):
        barrier.wait()
        try:
            results[i] = (True, fn())
        except Exception as exc:  # noqa: BLE001
            results[i] = (False, exc)

    threads = [threading.Thread(target=runner, args=(i, fn)) for i, fn in enumerate(jobs)]
    [t.start() for t in threads]
    [t.join(timeout=60) for t in threads]
    return results


def test_fifty_customers_one_seat(world):
    seat = world.seats[0]
    jobs = [lambda u=u: booking.reserve(u, world.show.id, [seat]) for u in world.customers[:50]]
    results = run_parallel(jobs)

    winners = [v for ok, v in results if ok]
    losers = [v for ok, v in results if not ok]
    assert len(winners) == 1, f"expected exactly one winner, got {len(winners)}"
    assert len(losers) == 49
    assert all(isinstance(e, AppError) and e.code == "SEATS_UNAVAILABLE" for e in losers), [repr(e) for e in losers if not isinstance(e, AppError)]

    assert db_rows("select count(*) from booking_seats where seat_id=:s and active", s=seat)[0][0] == 1
    assert db_rows("select status from show_seats where seat_id=:s and show_id=:sh", s=seat, sh=world.show.id)[0][0] == "LOCKED"


def test_overlapping_multi_seat_requests_are_all_or_nothing(world):
    """Random overlapping groups of seats, requested concurrently. No deadlocks, no partial holds, no double holds."""
    rng = random.Random(7)
    pool = world.seats[:8]
    wanted = [sorted(rng.sample(pool, 3)) for _ in range(40)]
    jobs = [lambda u=u, w=w: booking.reserve(u, world.show.id, w) for u, w in zip(world.customers[:40], wanted)]
    results = run_parallel(jobs)

    unexpected = [v for ok, v in results if not ok and not (isinstance(v, AppError) and v.code in ("SEATS_UNAVAILABLE", "TOO_MANY_HOLDS"))]
    assert not unexpected, [repr(e) for e in unexpected]
    winners = [v for ok, v in results if ok]
    assert 1 <= len(winners) <= 2  # 8 seats, groups of 3 -> at most 2 disjoint groups fit

    # invariant: every seat belongs to at most one active booking
    dupes = db_rows("select show_id, seat_id, count(*) from booking_seats where active group by 1,2 having count(*) > 1")
    assert dupes == []
    # invariant: each winning booking holds exactly the seats it asked for, all LOCKED by it
    for w in winners:
        rows = db_rows("select status, booking_id from show_seats where booking_id=:b order by seat_id", b=w["id"])
        assert len(rows) == len(w["seat_ids"]) == 3
        assert all(r[0] == "LOCKED" for r in rows)
    locked = db_rows("select count(*) from show_seats where status='LOCKED'")[0][0]
    assert locked == 3 * len(winners)  # no orphan partial holds from the losers


def test_five_selected_but_one_taken_books_none(world):
    first = booking.reserve(world.customers[0], world.show.id, [world.seats[2]])
    try:
        booking.reserve(world.customers[1], world.show.id, world.seats[:5])
        raise AssertionError("should have been rejected")
    except AppError as e:
        assert e.code == "SEATS_UNAVAILABLE"
        assert e.extra["seat_ids"] == [world.seats[2]]
    # none of the other four seats were held by the failed attempt
    assert db_rows("select count(*) from show_seats where status='LOCKED' and show_id=:s", s=world.show.id)[0][0] == 1
    assert first["status"] == "PENDING"
    # and they are immediately bookable by someone else
    ok = booking.reserve(world.customers[2], world.show.id, [world.seats[0], world.seats[1], world.seats[3], world.seats[4]])
    assert ok["status"] == "PENDING"


def test_expired_hold_is_released_lazily_and_swept(world, fast_hold):
    seat = world.seats[0]
    a = booking.reserve(world.customers[0], world.show.id, [seat])
    try:
        booking.reserve(world.customers[1], world.show.id, [seat])
        raise AssertionError("seat should still be held")
    except AppError as e:
        assert e.code == "SEATS_UNAVAILABLE"

    time.sleep(1.3)  # the hold's 1 second is up; no background worker is running

    b = booking.reserve(world.customers[1], world.show.id, [seat])  # lazily frees A's stale hold
    assert b["status"] == "PENDING"
    assert db_rows("select status from bookings where id=:i", i=a["id"])[0][0] == "EXPIRED"
    assert db_rows("select count(*) from booking_seats where seat_id=:s and active", s=seat)[0][0] == 1

    # sweeper path
    c = booking.reserve(world.customers[2], world.show.id, [world.seats[5]])
    time.sleep(1.3)
    assert booking.sweep_expired() >= 2
    assert db_rows("select status from bookings where id=:i", i=c["id"])[0][0] == "EXPIRED"
    assert db_rows("select count(*) from show_seats where status <> 'AVAILABLE'")[0][0] == 0


def test_race_between_expiry_and_new_booking(world, monkeypatch):
    """Sweeper, lazy expiry and fresh reservations all fighting over one seat.

    The hold is 3 s (not 1 s) so that the winner's own hold cannot lapse in the middle of the
    race on a slow machine - which would make a second, perfectly legitimate, booking possible.
    """
    monkeypatch.setattr(settings, "HOLD_SECONDS", 3)
    seat = world.seats[0]
    booking.reserve(world.customers[0], world.show.id, [seat])
    time.sleep(3.3)
    jobs = [lambda: booking.sweep_expired() for _ in range(3)] + [
        lambda u=u: booking.reserve(u, world.show.id, [seat]) for u in world.customers[1:11]
    ]
    results = run_parallel(jobs)
    reserved = [v for ok, v in results if ok and isinstance(v, dict)]
    assert len(reserved) == 1
    assert db_rows("select count(*) from booking_seats where seat_id=:s and active", s=seat)[0][0] == 1
