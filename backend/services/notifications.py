"""Notifications via a transactional outbox.

The booking transaction only INSERTs a notification_jobs row. A background worker sends it
later, with retries and exponential backoff. So a slow or failing email provider can never
make a booking fail or slow down the customer's response.
"""
import logging
from datetime import timedelta

from sqlalchemy import select

from ..config import settings
from ..database import session_scope
from ..models import NotificationJob, User
from .errors import now_utc

log = logging.getLogger("MovieDay.notify")
MAX_ATTEMPTS = 5


def enqueue(session, user_id: int, kind: str, payload: dict) -> None:
    session.add(NotificationJob(user_id=user_id, kind=kind, payload=payload))


def deliver(job: NotificationJob, user: User) -> None:
    """Pretend to send an email by writing it to ./outbox. Swap for SMTP / SES / Twilio."""
    settings.OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
    subjects = {
        "booking_confirmed": "Your MovieDay booking is confirmed",
        "booking_cancelled": "Your MovieDay booking was cancelled",
        "refund_initiated": "Your refund has been initiated",
        "booking_expired": "Your seat hold expired",
    }
    body = [
        f"To: {user.name} <{user.email}>",
        f"Subject: {subjects.get(job.kind, job.kind)}",
        "",
    ]
    body += [f"{k}: {v}" for k, v in job.payload.items()]
    path = settings.OUTBOX_DIR / f"{job.id:06d}_{job.kind}.txt"
    path.write_text("\n".join(body), encoding="utf-8")
    log.info("Notification %s sent -> %s", job.kind, user.email)


def process_due(batch: int = 20) -> int:
    sent = 0
    with session_scope() as s:
        jobs = (
            s.execute(
                select(NotificationJob)
                .where(NotificationJob.status == "PENDING", NotificationJob.next_attempt_at <= now_utc())
                .order_by(NotificationJob.id)
                .limit(batch)
                .with_for_update(skip_locked=True)
            )
            .scalars()
            .all()
        )
        for job in jobs:
            user = s.get(User, job.user_id)
            try:
                deliver(job, user)
                job.status = "SENT"
                job.sent_at = now_utc()
                sent += 1
            except Exception as exc:  # noqa: BLE001 - retry later, never lose the job
                job.attempts += 1
                job.last_error = str(exc)[:500]
                if job.attempts >= MAX_ATTEMPTS:
                    job.status = "FAILED"
                else:
                    job.next_attempt_at = now_utc() + timedelta(seconds=2 ** job.attempts)
    return sent
