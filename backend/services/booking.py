"""Booking engine: reserve (5 minute hold), expire, confirm, cancel.

How double booking is prevented - three independent layers:

 1. Redis: one atomic Lua script acquires ALL requested seat keys or none. Losers are
    rejected in microseconds without touching the database.
 2. PostgreSQL row locks: SELECT ... FOR UPDATE on the show_seats rows (always in seat-id
    order, so concurrent requests cannot deadlock each other), then a status check.
    This layer alone is enough; it is what protects us if Redis is flushed or down.
 3. A partial UNIQUE index on booking_seats(show_id, seat_id) WHERE active. Even a bug in
    our code cannot create two active bookings for one seat: the database refuses.
"""
import logging
import secrets
import time
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, OperationalError

from .. import cache, realtime
from ..config import settings
from ..database import SessionLocal, session_scope
from ..locks import get_lock_store
from ..models import (
    Booking,
    BookingSeat,
    Movie,
    Payment,
    Screen,
    Seat,
    Show,
    ShowSeat,
    Theatre,
    Ticket,
    User,
)
from . import audit, notifications, refunds, tickets
from .errors import AppError, now_utc

log = logging.getLogger("MovieDay.booking")


def _reference() -> str:
    return "BK" + secrets.token_hex(4).upper()


def _is_retryable(exc: OperationalError) -> bool:
    return getattr(getattr(exc, "orig", None), "sqlstate", None) in ("40P01", "40001")  # deadlock / serialization


def seat_label(seat: Seat) -> str:
    return f"{seat.row_label}{seat.seat_number}"


# ---------------------------------------------------------------------------------------- reserve
def reserve(user: User, show_id: int, seat_ids: list[int], channel: str = "ONLINE") -> dict:
    """Atomically hold seats for HOLD_SECONDS. All requested seats or none."""
    try:
        seat_ids = sorted({int(s) for s in seat_ids})
    except (TypeError, ValueError):
        raise AppError("BAD_SEATS", "Invalid seat selection.")
    if not seat_ids:
        raise AppError("NO_SEATS", "Select at least one seat.")
    if len(seat_ids) > settings.MAX_SEATS_PER_BOOKING:
        raise AppError("TOO_MANY_SEATS", f"You can book at most {settings.MAX_SEATS_PER_BOOKING} seats at a time.")

    now = now_utc()
    with SessionLocal() as s:
        show = s.get(Show, show_id)
        if show is None or show.status != "SCHEDULED":
            raise AppError("SHOW_NOT_FOUND", "This show is not available.", 404)
        grace = timedelta(minutes=15) if channel == "COUNTER" else timedelta(0)
        if show.start_time + grace <= now:
            raise AppError("SHOW_STARTED", "Booking is closed. This show has already started.", 409)
        if channel == "COUNTER":
            theatre_id = s.scalar(select(Screen.theatre_id).where(Screen.id == show.screen_id))
            if user.theatre_id != theatre_id:
                raise AppError("FORBIDDEN", "This show belongs to another theatre.", 403)
        valid = s.scalar(
            select(func.count()).select_from(ShowSeat).where(ShowSeat.show_id == show_id, ShowSeat.seat_id.in_(seat_ids))
        )
        if valid != len(seat_ids):
            raise AppError("INVALID_SEATS", "One or more seats do not belong to this show's screen.", 400)
        if channel == "ONLINE":
            pending = s.scalar(
                select(func.count()).select_from(Booking).where(
                    Booking.user_id == user.id, Booking.status == "PENDING", Booking.expires_at > now
                )
            )
            if pending >= settings.MAX_PENDING_BOOKINGS:
                raise AppError(
                    "TOO_MANY_HOLDS",
                    "You already have several unpaid seat holds. Complete or wait for them to expire.",
                    429,
                )

    token = secrets.token_hex(16)
    store = get_lock_store()

    # Layer 1: Redis atomic all-or-nothing lock
    conflicts = store.acquire_all(show_id, seat_ids, token, settings.HOLD_SECONDS)
    if conflicts:
        raise _unavailable(show_id, conflicts)

    effects: list[dict] = []
    try:
        for attempt in range(5):
            try:
                with session_scope() as s:
                    effects = []
                    result = _reserve_in_tx(s, user, show_id, seat_ids, token, channel, effects)
                break
            except OperationalError as exc:
                if _is_retryable(exc) and attempt < 4:
                    time.sleep(0.02 * (attempt + 1))
                    continue
                raise
    except IntegrityError:
        # Layer 3 fired: the unique index refused a second active booking for a seat.
        store.release_all(show_id, seat_ids, token)
        raise _unavailable(show_id, seat_ids)
    except BaseException:
        store.release_all(show_id, seat_ids, token)
        raise

    _after_commit(effects)
    realtime.seat_update(show_id, [{"seat_id": sid, "status": "LOCKED"} for sid in seat_ids])
    return result


def _unavailable(show_id: int, seat_ids: list[int]) -> AppError:
    with SessionLocal() as s:
        labels = [
            f"{r}{n}"
            for r, n in s.execute(select(Seat.row_label, Seat.seat_number).where(Seat.id.in_(seat_ids)).order_by(Seat.row_index, Seat.seat_number))
        ]
    return AppError(
        "SEATS_UNAVAILABLE",
        "Sorry, " + ", ".join(labels) + (" was" if len(labels) == 1 else " were") + " just taken. Please choose different seats.",
        409,
        seat_ids=seat_ids,
        labels=labels,
    )


def _reserve_in_tx(s, user: User, show_id: int, seat_ids: list[int], token: str, channel: str, effects: list) -> dict:
    # Layer 2: row locks, always in seat-id order (consistent ordering = no deadlocks between requests)
    def lock_rows():
        return (
            s.execute(
                select(ShowSeat)
                .where(ShowSeat.show_id == show_id, ShowSeat.seat_id.in_(seat_ids))
                .order_by(ShowSeat.seat_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            .scalars()
            .all()
        )

    rows = lock_rows()
    now = now_utc()
    stale = sorted({r.booking_id for r in rows if r.status == "LOCKED" and r.locked_until <= now})
    if stale:  # lazily release holds whose 5 minutes are up, even if the sweeper has not run yet
        for booking_id in stale:
            effect = expire_booking(s, booking_id)
            if effect:
                effects.append(effect)
        rows = lock_rows()
    taken = [r.seat_id for r in rows if r.status != "AVAILABLE"]
    if taken:
        raise _unavailable(show_id, taken)

    expires_at = now + timedelta(seconds=settings.HOLD_SECONDS)
    booking = Booking(
        reference=_reference(),
        user_id=user.id,
        show_id=show_id,
        status="PENDING",
        channel=channel,
        total_amount=sum(r.price for r in rows),
        lock_token=token,
        expires_at=expires_at,
    )
    s.add(booking)
    s.flush()
    for r in rows:
        s.add(BookingSeat(booking_id=booking.id, show_id=show_id, seat_id=r.seat_id, price=r.price, active=True))
        r.status = "LOCKED"
        r.locked_until = expires_at
        r.booking_id = booking.id
    s.flush()
    audit.log(s, user.id, "booking.reserved", "booking", booking.id, show_id=show_id, seats=seat_ids, channel=channel)
    return {
        "id": booking.id,
        "reference": booking.reference,
        "status": "PENDING",
        "show_id": show_id,
        "total_amount": booking.total_amount,
        "expires_at": expires_at.isoformat(),
        "hold_seconds": settings.HOLD_SECONDS,
        "seat_ids": seat_ids,
    }


# ---------------------------------------------------------------------------------------- expiry
def expire_booking(s, booking_id: int) -> dict | None:
    """Release an unpaid hold whose time is up. Returns side effects to run after commit."""
    booking = s.execute(select(Booking).where(Booking.id == booking_id).with_for_update()).scalar_one_or_none()
    if booking is None or booking.status != "PENDING" or booking.expires_at > now_utc():
        return None
    seat_ids = list(s.scalars(select(BookingSeat.seat_id).where(BookingSeat.booking_id == booking.id, BookingSeat.active)))
    booking.status = "EXPIRED"
    s.execute(update(BookingSeat).where(BookingSeat.booking_id == booking.id).values(active=False))
    s.execute(
        update(ShowSeat)
        .where(ShowSeat.booking_id == booking.id, ShowSeat.status == "LOCKED")
        .values(status="AVAILABLE", locked_until=None, booking_id=None)
    )
    audit.log(s, None, "booking.expired", "booking", booking.id, seats=seat_ids)
    if booking.channel == "ONLINE":
        notifications.enqueue(s, booking.user_id, "booking_expired", {"booking": booking.reference, "reason": "Payment was not completed in time"})
    return {"show_id": booking.show_id, "seat_ids": seat_ids, "token": booking.lock_token}


def sweep_expired(limit: int = 200) -> int:
    """Background job: release every hold that has passed its deadline."""
    effects = []
    with session_scope() as s:
        ids = s.scalars(
            select(Booking.id)
            .where(Booking.status == "PENDING", Booking.expires_at <= now_utc())
            .order_by(Booking.expires_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).all()
        for booking_id in ids:
            effect = expire_booking(s, booking_id)
            if effect:
                effects.append(effect)
    _after_commit(effects)
    return len(effects)


def _after_commit(effects: list[dict]) -> None:
    """Things that must happen only after the database commit succeeded."""
    store = get_lock_store()
    for e in effects:
        store.release_all(e["show_id"], e["seat_ids"], e["token"])
        realtime.seat_update(e["show_id"], [{"seat_id": sid, "status": "AVAILABLE"} for sid in e["seat_ids"]])


# ---------------------------------------------------------------------------------------- confirm
def confirm_in_tx(s, booking: Booking, payment: Payment) -> dict | None:
    """Turn a valid hold into a confirmed booking. Caller holds the booking row lock.

    Returns None when the hold is no longer valid (caller should refund instead).
    """
    now = now_utc()
    if booking.status != "PENDING" or booking.expires_at <= now:
        return None
    rows = s.execute(
        select(ShowSeat).where(ShowSeat.booking_id == booking.id).order_by(ShowSeat.seat_id).with_for_update()
    ).scalars().all()
    expected = s.scalar(select(func.count()).select_from(BookingSeat).where(BookingSeat.booking_id == booking.id, BookingSeat.active))
    if not rows or len(rows) != expected or any(r.status != "LOCKED" for r in rows):
        return None
    for r in rows:
        r.status = "BOOKED"
        r.locked_until = None
    booking.status = "CONFIRMED"
    booking.confirmed_at = now
    seat_ids = [r.seat_id for r in rows]
    tickets.issue_tickets(s, booking, seat_ids)
    labels = [seat_label(x) for x in s.scalars(select(Seat).where(Seat.id.in_(seat_ids)).order_by(Seat.row_index, Seat.seat_number))]
    movie_title = s.scalar(select(Movie.title).join(Show, Show.movie_id == Movie.id).where(Show.id == booking.show_id))
    notifications.enqueue(
        s,
        booking.user_id,
        "booking_confirmed",
        {"booking": booking.reference, "movie": movie_title, "seats": ", ".join(labels), "amount": f"Rs {booking.total_amount}"},
    )
    audit.log(s, booking.user_id, "booking.confirmed", "booking", booking.id, payment_id=payment.id, seats=seat_ids)
    return {"show_id": booking.show_id, "seat_ids": seat_ids, "token": booking.lock_token}


def confirm_counter_sale(user: User, booking_id: int) -> dict:
    """Walk-up customer paying cash at the theatre counter. Same inventory, same rules."""
    effect = None
    with session_scope() as s:
        booking = s.execute(select(Booking).where(Booking.id == booking_id).with_for_update()).scalar_one_or_none()
        if booking is None or booking.user_id != user.id or booking.channel != "COUNTER":
            raise AppError("NOT_FOUND", "Booking not found.", 404)
        payment = Payment(
            booking_id=booking.id,
            idempotency_key=f"cash-{booking.id}",
            gateway_ref=f"CASH-{booking.reference}",
            amount=booking.total_amount,
            method="CASH",
            status="SUCCESS",
        )
        s.add(payment)
        s.flush()
        effect = confirm_in_tx(s, booking, payment)
        if effect is None:
            raise AppError("HOLD_EXPIRED", "The hold expired. Please select the seats again.", 409)
    _after_commit_booked([effect])
    cache.invalidate("movies")
    return get_booking(user, booking_id)


def _after_commit_booked(effects: list[dict]) -> None:
    store = get_lock_store()
    for e in effects:
        store.release_all(e["show_id"], e["seat_ids"], e["token"])  # DB now says BOOKED; the temp lock is done
        realtime.seat_update(e["show_id"], [{"seat_id": sid, "status": "BOOKED"} for sid in e["seat_ids"]])


# ---------------------------------------------------------------------------------------- cancel
def cancel_booking(user: User, booking_id: int) -> dict:
    effect = None
    status_after = None
    with session_scope() as s:
        booking = s.execute(select(Booking).where(Booking.id == booking_id).with_for_update()).scalar_one_or_none()
        if booking is None:
            raise AppError("NOT_FOUND", "Booking not found.", 404)
        show = s.get(Show, booking.show_id)
        theatre_id = s.scalar(select(Screen.theatre_id).where(Screen.id == show.screen_id))
        privileged = user.role == "admin" or (user.role == "theatre" and user.theatre_id == theatre_id)
        if booking.user_id != user.id and not privileged:
            raise AppError("NOT_FOUND", "Booking not found.", 404)
        if booking.status not in ("PENDING", "CONFIRMED"):
            raise AppError("NOT_CANCELLABLE", f"This booking is already {booking.status.lower()}.", 409)

        if booking.status == "CONFIRMED":
            if not privileged and show.start_time - now_utc() < timedelta(minutes=settings.CANCEL_CUTOFF_MINUTES):
                raise AppError(
                    "CANCEL_WINDOW_CLOSED",
                    f"Bookings can only be cancelled up to {settings.CANCEL_CUTOFF_MINUTES // 60} hours before the show.",
                    409,
                )
            used = s.scalar(select(func.count()).select_from(Ticket).where(Ticket.booking_id == booking.id, Ticket.status == "USED"))
            if used:
                raise AppError("TICKET_USED", "A ticket from this booking has already been used.", 409)
            s.execute(update(Ticket).where(Ticket.booking_id == booking.id).values(status="CANCELLED"))

        seat_ids = list(s.scalars(select(BookingSeat.seat_id).where(BookingSeat.booking_id == booking.id, BookingSeat.active)))
        # release in seat order, same ordering rule as reserve()
        s.execute(select(ShowSeat).where(ShowSeat.booking_id == booking.id).order_by(ShowSeat.seat_id).with_for_update())
        s.execute(update(BookingSeat).where(BookingSeat.booking_id == booking.id).values(active=False))
        s.execute(
            update(ShowSeat)
            .where(ShowSeat.booking_id == booking.id)
            .values(status="AVAILABLE", locked_until=None, booking_id=None)
        )
        booking.status = "CANCELLED"
        booking.cancelled_at = now_utc()
        paid = s.execute(select(Payment).where(Payment.booking_id == booking.id, Payment.status == "SUCCESS").with_for_update()).scalars().all()
        for payment in paid:
            refunds.start_refund(s, payment, booking, "Booking cancelled by customer" if booking.user_id == user.id else "Booking cancelled by staff")
        notifications.enqueue(s, booking.user_id, "booking_cancelled", {"booking": booking.reference})
        audit.log(s, user.id, "booking.cancelled", "booking", booking.id, seats=seat_ids)
        effect = {"show_id": booking.show_id, "seat_ids": seat_ids, "token": booking.lock_token}
        status_after = booking.status
    _after_commit([effect])
    refunds.process_pending_refunds()
    cache.invalidate("movies")
    return {"id": booking_id, "status": status_after}


# ---------------------------------------------------------------------------------------- read
def _serialize(s, booking: Booking) -> dict:
    show = s.get(Show, booking.show_id)
    movie = s.get(Movie, show.movie_id)
    screen = s.get(Screen, show.screen_id)
    theatre = s.get(Theatre, screen.theatre_id)
    seat_rows = s.execute(
        select(BookingSeat, Seat)
        .join(Seat, Seat.id == BookingSeat.seat_id)
        .where(BookingSeat.booking_id == booking.id)
        .order_by(Seat.row_index, Seat.seat_number)
    ).all()
    ticket_rows = {
        t.seat_id: t for t in s.scalars(select(Ticket).where(Ticket.booking_id == booking.id))
    }
    payments = s.scalars(select(Payment).where(Payment.booking_id == booking.id).order_by(Payment.id)).all()
    seats = []
    for bs, seat in seat_rows:
        t = ticket_rows.get(seat.id)
        seats.append(
            {
                "seat_id": seat.id,
                "label": seat_label(seat),
                "category": seat.category,
                "price": bs.price,
                "ticket": {"token": t.token, "status": t.status} if t else None,
            }
        )
    expires_at = booking.expires_at
    return {
        "id": booking.id,
        "reference": booking.reference,
        "status": booking.status,
        "channel": booking.channel,
        "total_amount": booking.total_amount,
        "expires_at": expires_at.isoformat(),
        "seconds_left": max(0, int((expires_at - now_utc()).total_seconds())) if booking.status == "PENDING" else 0,
        "created_at": booking.created_at.isoformat() if booking.created_at else None,
        "show": {
            "id": show.id,
            "start_time": show.start_time.isoformat(),
            "end_time": show.end_time.isoformat(),
            "movie_id": movie.id,
            "movie": movie.title,
            "hue": movie.hue,
            "screen": screen.name,
            "theatre": theatre.name,
            "city": theatre.city,
        },
        "seats": seats,
        "payments": [
            {"id": p.id, "status": p.status, "method": p.method, "amount": p.amount, "failure_reason": p.failure_reason}
            for p in payments
        ],
    }


def get_booking(user: User, booking_id: int) -> dict:
    with SessionLocal() as s:
        booking = s.get(Booking, booking_id)
        if booking is None:
            raise AppError("NOT_FOUND", "Booking not found.", 404)
        if booking.user_id != user.id and user.role != "admin":
            raise AppError("NOT_FOUND", "Booking not found.", 404)
        return _serialize(s, booking)


def list_bookings(user: User) -> list[dict]:
    with SessionLocal() as s:
        rows = s.scalars(select(Booking).where(Booking.user_id == user.id, Booking.channel == "ONLINE").order_by(Booking.id.desc()).limit(50)).all()
        return [_serialize(s, b) for b in rows]
