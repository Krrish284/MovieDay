"""Payment lifecycle, idempotency and reconciliation.

The golden rule: a successful payment alone never produces a ticket. A ticket exists only
if, in ONE database transaction, the payment succeeded AND the hold on the seats is still
valid. Otherwise the payment is refunded (a compensating transaction).

Every gateway outcome - the synchronous response, the webhook, or a reconciliation poll -
funnels through handle_event(), which records each event id once. Replays do nothing.
"""
import logging
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .. import cache, gateway_sim
from ..config import settings
from ..database import SessionLocal, session_scope
from ..models import Booking, BookingSeat, Payment, PaymentEvent, Refund, ShowSeat, Ticket, User
from . import audit, booking as booking_service, refunds
from .errors import AppError, now_utc

log = logging.getLogger("MovieDay.payment")
METHODS = {"CARD", "UPI", "NETBANKING"}


def pay(user: User, booking_id: int, idempotency_key: str, method: str, card: str = "", vpa: str = "", scenario: str = "normal") -> dict:
    method = (method or "").upper()
    if method not in METHODS:
        raise AppError("BAD_METHOD", "Choose a valid payment method.")
    if not idempotency_key or len(idempotency_key) > 80:
        raise AppError("NO_IDEMPOTENCY_KEY", "An Idempotency-Key header is required so a double click cannot charge twice.")

    with session_scope() as s:
        # Serialise concurrent pay clicks for the same booking by locking the booking row.
        booking = s.execute(select(Booking).where(Booking.id == booking_id).with_for_update()).scalar_one_or_none()
        if booking is None or booking.user_id != user.id:
            raise AppError("NOT_FOUND", "Booking not found.", 404)
        existing = s.scalar(select(Payment).where(Payment.idempotency_key == idempotency_key))
        if existing is not None:
            if existing.booking_id != booking.id:
                raise AppError("KEY_REUSED", "That Idempotency-Key belongs to a different booking.", 409)
            payment_id = existing.id
            replay = True
        else:
            if booking.status != "PENDING":
                raise AppError("NOT_PAYABLE", f"This booking is {booking.status.lower()} and cannot be paid.", 409)
            if booking.expires_at <= now_utc():
                raise AppError("HOLD_EXPIRED", "Your 5 minute seat hold has expired. Please select your seats again.", 409)
            in_flight = s.scalar(
                select(func.count()).select_from(Payment).where(Payment.booking_id == booking.id, Payment.status.in_(("PENDING", "SUCCESS")))
            )
            if in_flight:
                raise AppError("PAYMENT_IN_PROGRESS", "A payment for this booking is already in progress.", 409)
            payment = Payment(
                booking_id=booking.id,
                idempotency_key=idempotency_key,
                amount=booking.total_amount,
                method=method,
                status="PENDING",
            )
            s.add(payment)
            s.flush()
            payment_id = payment.id
            audit.log(s, user.id, "payment.started", "payment", payment.id, booking=booking.reference, amount=payment.amount, method=method)
            replay = False
            amount = payment.amount

    if replay:
        return _state(user, booking_id, payment_id)

    # Talk to the gateway OUTSIDE any database transaction.
    try:
        record = gateway_sim.charge(idempotency_key, payment_id, amount, method, card, vpa, scenario)
    except gateway_sim.GatewayTimeout:
        # We do not know the outcome. Payment stays PENDING; the gateway webhook or the
        # reconciliation job will settle it.
        return _state(user, booking_id, payment_id, processing=True)
    handle_event(gateway_sim.build_event(record))
    return _state(user, booking_id, payment_id)


def handle_event(event: dict) -> dict:
    """Apply a gateway outcome exactly once. Safe to call any number of times with the same event."""
    effect_booked = None
    with SessionLocal() as probe:
        booking_id = probe.scalar(select(Payment.booking_id).where(Payment.id == event["payment_id"]))
    if booking_id is None:
        return {"ignored": True}

    with session_scope() as s:
        # Lock order everywhere: booking first, then payment.
        booking = s.execute(select(Booking).where(Booking.id == booking_id).with_for_update()).scalar_one()
        inserted = s.execute(
            pg_insert(PaymentEvent)
            .values(event_id=event["event_id"], payment_id=event["payment_id"], payload=event)
            .on_conflict_do_nothing(index_elements=["event_id"])
            .returning(PaymentEvent.event_id)
        ).scalar_one_or_none()
        if inserted is None:  # this event id was already processed: replay, do nothing
            return {"duplicate": True}
        payment = s.execute(select(Payment).where(Payment.id == event["payment_id"]).with_for_update()).scalar_one()

        if event["status"] == "FAILED":
            if payment.status == "PENDING":
                payment.status = "FAILED"
                payment.failure_reason = event.get("reason") or "Payment failed"
                payment.gateway_ref = event["gateway_ref"]
                audit.log(s, booking.user_id, "payment.failed", "payment", payment.id, reason=payment.failure_reason)
            return {"payment": "FAILED"}

        # SUCCESS
        if payment.status in ("SUCCESS", "REFUNDED"):
            return {"payment": payment.status}
        payment.gateway_ref = event["gateway_ref"]
        payment.status = "SUCCESS"
        audit.log(s, booking.user_id, "payment.succeeded", "payment", payment.id, gateway_ref=event["gateway_ref"])
        effect_booked = booking_service.confirm_in_tx(s, booking, payment)
        if effect_booked is None:
            reason = {
                "EXPIRED": "Payment arrived after the 5 minute seat hold expired",
                "CANCELLED": "Booking was cancelled before the payment completed",
                "CONFIRMED": "Duplicate payment for an already confirmed booking",
            }.get(booking.status, "Seats could no longer be guaranteed")
            refunds.start_refund(s, payment, booking, reason)
            outcome = {"payment": "REFUNDED", "reason": reason}
        else:
            outcome = {"payment": "SUCCESS", "booking": "CONFIRMED"}

    if effect_booked:
        booking_service._after_commit_booked([effect_booked])
        cache.invalidate("movies")
    else:
        refunds.process_pending_refunds()
    return outcome


def _state(user: User, booking_id: int, payment_id: int, processing: bool = False) -> dict:
    data = booking_service.get_booking(user, booking_id)
    payment = next((p for p in data["payments"] if p["id"] == payment_id), None)
    return {"processing": processing or (payment is not None and payment["status"] == "PENDING"), "payment": payment, "booking": data}


# ---------------------------------------------------------------------------------------- reconciliation
def reconcile_pending() -> dict:
    """Settle payments stuck in PENDING by asking the gateway what really happened."""
    cutoff = now_utc() - timedelta(seconds=settings.PENDING_PAYMENT_RECONCILE_AFTER)
    with SessionLocal() as s:
        stuck = s.execute(
            select(Payment.id, Payment.idempotency_key).where(Payment.status == "PENDING", Payment.created_at <= cutoff)
        ).all()
    settled = 0
    for payment_id, key in stuck:
        record = gateway_sim.find_by_idempotency(key)
        if record is None:
            # The gateway never saw it: the charge did not happen. Fail the attempt so the customer can retry.
            handle_event(
                {
                    "event_id": f"recon_{payment_id}_NOTSEEN",
                    "payment_id": payment_id,
                    "gateway_ref": f"none-{payment_id}",
                    "status": "FAILED",
                    "reason": "Gateway has no record of this charge",
                }
            )
        else:
            handle_event(gateway_sim.build_event(record))
        settled += 1
    return {"checked": len(stuck), "settled": settled, "refunds_processed": refunds.process_pending_refunds()}


def find_discrepancies() -> dict:
    """Invariants that must always hold. Anything returned here deserves a human look."""
    now = now_utc()
    with SessionLocal() as s:
        paid_not_confirmed = s.execute(
            select(Payment.id, Booking.reference, Booking.status)
            .join(Booking, Booking.id == Payment.booking_id)
            .where(Payment.status == "SUCCESS", Booking.status != "CONFIRMED")
        ).all()
        confirmed_not_paid = s.execute(
            select(Booking.id, Booking.reference)
            .where(
                Booking.status == "CONFIRMED",
                ~select(Payment.id).where(Payment.booking_id == Booking.id, Payment.status == "SUCCESS").exists(),
            )
        ).all()
        stuck_payments = s.execute(
            select(Payment.id, Booking.reference)
            .join(Booking, Booking.id == Payment.booking_id)
            .where(Payment.status == "PENDING", Payment.created_at <= now - timedelta(seconds=settings.PENDING_PAYMENT_RECONCILE_AFTER))
        ).all()
        orphan_booked = s.execute(
            select(ShowSeat.show_id, ShowSeat.seat_id)
            .where(
                ShowSeat.status == "BOOKED",
                ~select(BookingSeat.id).where(BookingSeat.show_id == ShowSeat.show_id, BookingSeat.seat_id == ShowSeat.seat_id, BookingSeat.active).exists(),
            )
        ).all()
        expired_locks = s.scalar(
            select(func.count()).select_from(ShowSeat).where(ShowSeat.status == "LOCKED", ShowSeat.locked_until < now - timedelta(seconds=30))
        )
        ticket_mismatch = s.execute(
            select(Booking.id, Booking.reference)
            .where(Booking.status == "CONFIRMED")
            .where(
                select(func.count()).select_from(Ticket).where(Ticket.booking_id == Booking.id, Ticket.status != "CANCELLED").scalar_subquery()
                != select(func.count()).select_from(BookingSeat).where(BookingSeat.booking_id == Booking.id).scalar_subquery()
            )
        ).all()
        pending_refunds = s.scalar(select(func.count()).select_from(Refund).where(Refund.status == "PENDING"))
    items = {
        "paid_but_not_confirmed": [{"payment_id": a, "booking": b, "booking_status": c} for a, b, c in paid_not_confirmed],
        "confirmed_without_payment": [{"booking_id": a, "booking": b} for a, b in confirmed_not_paid],
        "stuck_pending_payments": [{"payment_id": a, "booking": b} for a, b in stuck_payments],
        "booked_seats_without_booking": [{"show_id": a, "seat_id": b} for a, b in orphan_booked],
        "ticket_count_mismatch": [{"booking_id": a, "booking": b} for a, b in ticket_mismatch],
        "overdue_seat_locks": expired_locks,
        "pending_refunds": pending_refunds,
    }
    total = sum(len(v) if isinstance(v, list) else v for v in items.values())
    return {"ok": total == 0, "total": total, "items": items}


gateway_sim.set_webhook_handler(handle_event)
