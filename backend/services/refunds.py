"""Refunds are compensating transactions: they undo a payment that cannot become a booking."""
import logging

from sqlalchemy import select

from .. import gateway_sim
from ..database import session_scope
from ..models import Payment, Refund
from . import audit, notifications

log = logging.getLogger("MovieDay.refunds")


def start_refund(session, payment: Payment, booking, reason: str) -> Refund | None:
    """Mark a SUCCESS payment as REFUNDED and queue the money movement. Runs inside the caller's transaction."""
    if payment.status != "SUCCESS":
        return None
    payment.status = "REFUNDED"
    refund = Refund(payment_id=payment.id, booking_id=booking.id, amount=payment.amount, reason=reason)
    session.add(refund)
    notifications.enqueue(
        session,
        booking.user_id,
        "refund_initiated",
        {"booking": booking.reference, "amount": f"Rs {payment.amount}", "reason": reason},
    )
    audit.log(session, None, "refund.initiated", "payment", payment.id, booking=booking.reference, reason=reason, amount=payment.amount)
    return refund


def process_pending_refunds(limit: int = 50) -> int:
    """Talk to the gateway AFTER the database commit. Safe to call repeatedly (idempotent)."""
    done = 0
    with session_scope() as s:
        refunds = (
            s.execute(
                select(Refund).where(Refund.status == "PENDING").order_by(Refund.id).limit(limit).with_for_update(skip_locked=True)
            )
            .scalars()
            .all()
        )
        for refund in refunds:
            payment = s.get(Payment, refund.payment_id)
            try:
                gateway_sim.refund(payment.gateway_ref or f"unknown-{payment.id}")
                refund.status = "PROCESSED"
                done += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("Refund %s will be retried: %s", refund.id, exc)
    return done
