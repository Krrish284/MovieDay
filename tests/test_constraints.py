"""Rules that PostgreSQL itself enforces - these hold even if application code has a bug."""
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.database import session_scope
from backend.services import booking, catalog
from backend.services.errors import AppError, now_utc


def test_overlapping_shows_rejected_by_database(world):
    start = world.show.start_time + timedelta(minutes=30)  # inside the existing show
    with pytest.raises(IntegrityError) as e:
        with session_scope() as s:
            s.execute(
                text(
                    "insert into shows (movie_id, screen_id, start_time, end_time, buffer_end, status) "
                    "values (:m, :s, :st, :en, :be, 'SCHEDULED')"
                ),
                {"m": world.movie.id, "s": world.screen1.id, "st": start, "en": start + timedelta(hours=2), "be": start + timedelta(hours=2, minutes=30)},
            )
    assert "shows_no_overlap" in str(e.value)


def test_cleaning_buffer_is_enforced_through_the_service(world):
    ends = world.show.end_time
    with pytest.raises(AppError) as e:  # starts 10 minutes after the previous show ends: buffer is 30
        catalog.create_show(world.theatre_user, world.movie.id, world.screen1.id, ends + timedelta(minutes=10), {})
    assert e.value.code == "SCREEN_BUSY"
    ok = catalog.create_show(world.theatre_user, world.movie.id, world.screen1.id, ends + timedelta(minutes=31), {"STANDARD": 275})
    assert ok["id"]
    price = text("select distinct price from show_seats where show_id=:i and seat_id in (select id from seats where category='STANDARD')")
    with session_scope() as s:
        assert [r[0] for r in s.execute(price, {"i": ok["id"]})] == [275]


def test_same_time_on_different_screens_is_fine(world):
    ok = catalog.create_show(world.theatre_user, world.movie.id, world.screen2.id, world.show.start_time, {})
    assert ok["id"]


def test_cannot_schedule_in_the_past_or_on_another_theatres_screen(world):
    with pytest.raises(AppError) as e:
        catalog.create_show(world.theatre_user, world.movie.id, world.screen1.id, now_utc() - timedelta(hours=1), {})
    assert e.value.code == "PAST_SHOW"
    with pytest.raises(AppError) as e:
        catalog.create_show(world.theatre_user, world.movie.id, world.screen3.id, now_utc() + timedelta(days=9), {})
    assert e.value.code == "FORBIDDEN"


def test_show_seat_must_belong_to_the_shows_screen(world):
    """Seat from Screen 2 cannot be attached to a show that plays on Screen 1."""
    with pytest.raises(IntegrityError):
        with session_scope() as s:
            s.execute(
                text("insert into show_seats (show_id, seat_id, screen_id, status, price) values (:sh, :seat, :scr, 'AVAILABLE', 100)"),
                {"sh": world.show.id, "seat": world.seats2[0], "scr": world.screen1.id},
            )


def test_reserving_a_seat_from_another_screen_is_rejected(world):
    with pytest.raises(AppError) as e:
        booking.reserve(world.customers[0], world.show.id, [world.seats2[0]])
    assert e.value.code == "INVALID_SEATS"


def test_database_refuses_two_active_bookings_for_one_seat(world):
    """The last line of defence, exercised directly with raw SQL (bypassing all Python checks)."""
    b = booking.reserve(world.customers[0], world.show.id, [world.seats[0]])
    with pytest.raises(IntegrityError) as e:
        with session_scope() as s:
            s.execute(
                text(
                    "insert into bookings (reference, user_id, show_id, status, channel, total_amount, lock_token, expires_at) "
                    "values ('BKRAW', :u, :sh, 'PENDING', 'ONLINE', 1, 'x', now() + interval '5 minutes')"
                ),
                {"u": world.customers[1].id, "sh": world.show.id},
            )
            bid = s.execute(text("select id from bookings where reference='BKRAW'")).scalar_one()
            s.execute(
                text("insert into booking_seats (booking_id, show_id, seat_id, price, active) values (:b, :sh, :seat, 1, true)"),
                {"b": bid, "sh": world.show.id, "seat": world.seats[0]},
            )
    assert "uq_active_booking_seat" in str(e.value)
    assert b["status"] == "PENDING"


def test_inconsistent_seat_state_is_rejected(world):
    with pytest.raises(IntegrityError):  # LOCKED requires a deadline; AVAILABLE cannot have an owner
        with session_scope() as s:
            s.execute(text("update show_seats set status='LOCKED' where show_id=:i and seat_id=:s"), {"i": world.show.id, "s": world.seats[0]})


def test_past_and_started_shows_are_not_listed_or_bookable(world):
    with session_scope() as s:
        s.execute(
            text("update shows set start_time = now() - interval '10 minutes', end_time = now() + interval '90 minutes', buffer_end = now() + interval '2 hours' where id=:i"),
            {"i": world.show.id},
        )
    detail = catalog.movie_detail(world.movie.id)
    listed = [sh["id"] for t in detail["theatres"] for sh in t["shows"]]
    assert world.show.id not in listed and world.show_soon.id in listed
    with pytest.raises(AppError) as e:
        booking.reserve(world.customers[0], world.show.id, [world.seats[0]])
    assert e.value.code == "SHOW_STARTED"


def test_seat_count_validations(world):
    with pytest.raises(AppError) as e:
        booking.reserve(world.customers[0], world.show.id, world.seats[:7])
    assert e.value.code == "TOO_MANY_SEATS"
    with pytest.raises(AppError) as e:
        booking.reserve(world.customers[0], world.show.id, [])
    assert e.value.code == "NO_SEATS"
