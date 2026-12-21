"""Administration: platform statistics, anonymised analytics, support, audit trail, health."""
import hashlib

from sqlalchemy import case, func, select

from .. import cache
from ..config import settings
from ..database import SessionLocal, session_scope
from ..locks import get_lock_store
from ..models import AuditLog, Booking, Movie, NotificationJob, Payment, Refund, Show, ShowSeat, SupportRequest, Theatre, Screen, Ticket, User
from ..redis_client import get_redis
from .errors import AppError, now_utc


def stats() -> dict:
    now = now_utc()
    with SessionLocal() as s:
        revenue = s.scalar(select(func.coalesce(func.sum(Payment.amount), 0)).where(Payment.status == "SUCCESS"))
        refunded = s.scalar(select(func.coalesce(func.sum(Refund.amount), 0)))
        by_status = dict(s.execute(select(Booking.status, func.count()).group_by(Booking.status)).all())
        tickets_sold = s.scalar(select(func.count()).select_from(Ticket).where(Ticket.status != "CANCELLED"))
        tickets_used = s.scalar(select(func.count()).select_from(Ticket).where(Ticket.status == "USED"))
        users = s.scalar(select(func.count()).select_from(User).where(User.role == "customer"))
        upcoming = s.execute(
            select(
                func.count(func.distinct(Show.id)),
                func.count().filter(ShowSeat.status == "BOOKED"),
                func.count(),
            )
            .select_from(Show)
            .join(ShowSeat, ShowSeat.show_id == Show.id)
            .where(Show.start_time > now, Show.status == "SCHEDULED")
        ).one()
        occupancy = round(100 * upcoming[1] / upcoming[2], 1) if upcoming[2] else 0.0
        return {
            "revenue": int(revenue),
            "refunded": int(refunded),
            "bookings_by_status": by_status,
            "tickets_sold": tickets_sold,
            "tickets_scanned": tickets_used,
            "customers": users,
            "upcoming_shows": upcoming[0],
            "occupancy_percent": occupancy,
        }


def analytics() -> dict:
    """Analyst view. Customer identity is never exposed: only salted hashes for counting uniques."""
    with SessionLocal() as s:
        by_movie = s.execute(
            select(Movie.title, func.count(Ticket.id), func.coalesce(func.sum(ShowSeat.price), 0))
            .join(Show, Show.movie_id == Movie.id)
            .join(Ticket, Ticket.show_id == Show.id)
            .join(ShowSeat, (ShowSeat.show_id == Ticket.show_id) & (ShowSeat.seat_id == Ticket.seat_id))
            .where(Ticket.status != "CANCELLED")
            .group_by(Movie.title)
            .order_by(func.count(Ticket.id).desc())
        ).all()
        by_hour = s.execute(
            select(func.extract("hour", Show.start_time), func.count(Ticket.id))
            .join(Ticket, Ticket.show_id == Show.id)
            .where(Ticket.status != "CANCELLED")
            .group_by(func.extract("hour", Show.start_time))
            .order_by(func.extract("hour", Show.start_time))
        ).all()
        by_category = s.execute(
            select(ShowSeat.price, func.count())
            .where(ShowSeat.status == "BOOKED")
            .group_by(ShowSeat.price)
            .order_by(ShowSeat.price)
        ).all()
        buyers = s.scalars(select(Booking.user_id).where(Booking.status == "CONFIRMED")).all()
        anonymised = {hashlib.sha256(f"{settings.SECRET_KEY}:{u}".encode()).hexdigest()[:10] for u in buyers}
        return {
            "by_movie": [{"movie": t, "tickets": int(n), "revenue": int(r)} for t, n, r in by_movie],
            "by_hour_utc": [{"hour": int(h), "tickets": int(n)} for h, n in by_hour],
            "by_price": [{"price": int(p), "tickets": int(n)} for p, n in by_category],
            "unique_buyers": len(anonymised),
            "note": "Customer identities are anonymised; no names, emails or phone numbers are included.",
        }


def audit_logs(limit: int = 100) -> list[dict]:
    with SessionLocal() as s:
        rows = s.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)).all()
        return [
            {"id": r.id, "actor": r.actor_user_id, "action": r.action, "entity": r.entity, "entity_id": r.entity_id, "detail": r.detail, "at": r.created_at.isoformat()}
            for r in rows
        ]


def list_support(status: str | None = None) -> list[dict]:
    with SessionLocal() as s:
        q = select(SupportRequest, User.name).join(User, User.id == SupportRequest.user_id).order_by(SupportRequest.id.desc()).limit(100)
        if status:
            q = q.where(SupportRequest.status == status)
        return [
            {"id": r.id, "customer": name, "subject": r.subject, "message": r.message, "status": r.status, "resolution": r.resolution, "booking_id": r.booking_id, "at": r.created_at.isoformat()}
            for r, name in s.execute(q).all()
        ]


def resolve_support(request_id: int, resolution: str) -> dict:
    with session_scope() as s:
        req = s.get(SupportRequest, request_id)
        if req is None:
            raise AppError("NOT_FOUND", "Request not found.", 404)
        req.status = "RESOLVED"
        req.resolution = (resolution or "").strip()[:1000] or "Resolved"
    return {"ok": True}


def health() -> dict:
    db_ok = True
    try:
        with SessionLocal() as s:
            s.execute(select(1))
    except Exception:  # noqa: BLE001
        db_ok = False
    redis_ok = get_redis() is not None
    with SessionLocal() as s:
        pending_jobs = s.scalar(select(func.count()).select_from(NotificationJob).where(NotificationJob.status == "PENDING"))
        failed_jobs = s.scalar(select(func.count()).select_from(NotificationJob).where(NotificationJob.status == "FAILED"))
        overdue = s.scalar(
            select(func.count()).select_from(Booking).where(Booking.status == "PENDING", Booking.expires_at < now_utc())
        )
    return {
        "database": db_ok,
        "redis": redis_ok,
        "lock_backend": get_lock_store().name,
        "pending_notifications": pending_jobs,
        "failed_notifications": failed_jobs,
        "unreleased_expired_holds": overdue,
        "workers_enabled": settings.ENABLE_WORKERS,
    }
