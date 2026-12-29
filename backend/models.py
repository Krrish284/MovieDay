"""Database schema.

Key integrity rules enforced by PostgreSQL itself (not just by Python):

* shows_no_overlap      - exclusion constraint: two shows on one screen can never overlap,
                          including the cleaning buffer after each show.
* show_seats composite FKs - a show can only contain seats that physically belong to the
                          screen the show is played on.
* uq_active_booking_seat - partial unique index: a (show, seat) can belong to at most ONE
                          active booking. This is the last line of defence against double booking.
* uq_active_ticket_seat  - same idea for tickets.
* money is stored as whole rupees (integers) to avoid floating point errors.
"""
from datetime import datetime

from sqlalchemy import (
    DDL,
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


event.listen(Base.metadata, "before_create", DDL("CREATE EXTENSION IF NOT EXISTS btree_gist"))

TZ = DateTime(timezone=True)


def _now():
    return func.now()


# --------------------------------------------------------------------------- identity
class Theatre(Base):
    __tablename__ = "theatres"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    city: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    address: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=_now())
    __table_args__ = (UniqueConstraint("name", "city", name="uq_theatre_name_city"),)

    screens: Mapped[list["Screen"]] = relationship(back_populates="theatre")


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    phone: Mapped[str | None] = mapped_column(String(32))
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="customer")
    theatre_id: Mapped[int | None] = mapped_column(ForeignKey("theatres.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=_now())
    __table_args__ = (
        CheckConstraint("role IN ('customer','theatre','admin','checker')", name="ck_user_role"),
        CheckConstraint(
            "(role IN ('theatre','checker')) = (theatre_id IS NOT NULL)", name="ck_user_theatre_role"
        ),
    )


# --------------------------------------------------------------------------- infrastructure
class Screen(Base):
    __tablename__ = "screens"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    theatre_id: Mapped[int] = mapped_column(ForeignKey("theatres.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    # Auditorium geometry (metres). Used by the 3D "view from my seat" feature.
    screen_width_m: Mapped[float] = mapped_column(nullable=False, default=12.0)
    screen_height_m: Mapped[float] = mapped_column(nullable=False, default=5.2)
    screen_bottom_m: Mapped[float] = mapped_column(nullable=False, default=1.4)
    first_row_distance_m: Mapped[float] = mapped_column(nullable=False, default=5.0)
    row_spacing_m: Mapped[float] = mapped_column(nullable=False, default=1.1)
    seat_spacing_m: Mapped[float] = mapped_column(nullable=False, default=0.62)
    rake_rise_m: Mapped[float] = mapped_column(nullable=False, default=0.2)
    aisle_after_col: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    aisle_width_m: Mapped[float] = mapped_column(nullable=False, default=1.2)
    __table_args__ = (
        UniqueConstraint("theatre_id", "name", name="uq_screen_name_per_theatre"),
        UniqueConstraint("id", "theatre_id", name="uq_screen_id_theatre"),
    )

    theatre: Mapped[Theatre] = relationship(back_populates="screens")


class Seat(Base):
    __tablename__ = "seats"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    screen_id: Mapped[int] = mapped_column(ForeignKey("screens.id"), nullable=False, index=True)
    row_label: Mapped[str] = mapped_column(String(3), nullable=False)
    seat_number: Mapped[int] = mapped_column(Integer, nullable=False)
    row_index: Mapped[int] = mapped_column(Integer, nullable=False)  # 0 = closest to the screen
    category: Mapped[str] = mapped_column(String(16), nullable=False)
    base_price: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (
        UniqueConstraint("screen_id", "row_label", "seat_number", name="uq_seat_position"),
        UniqueConstraint("id", "screen_id", name="uq_seat_id_screen"),
        CheckConstraint("category IN ('ECONOMY','STANDARD','PREMIUM','RECLINER')", name="ck_seat_category"),
        CheckConstraint("base_price >= 0", name="ck_seat_price"),
    )


# --------------------------------------------------------------------------- entertainment
class Movie(Base):
    __tablename__ = "movies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    duration_min: Mapped[int] = mapped_column(Integer, nullable=False)
    language: Mapped[str] = mapped_column(String(40), nullable=False, default="English")
    genre: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    release_date: Mapped[datetime] = mapped_column(TZ, nullable=False)
    hue: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # accent colour (fallback poster, 3D screen glow)
    poster_url: Mapped[str | None] = mapped_column(String(300))
    tmdb_id: Mapped[int | None] = mapped_column(Integer, unique=True)
    __table_args__ = (CheckConstraint("duration_min > 0", name="ck_movie_duration"),)


class Review(Base):
    __tablename__ = "reviews"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    movie_id: Mapped[int] = mapped_column(ForeignKey("movies.id"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=_now())
    __table_args__ = (
        UniqueConstraint("movie_id", "user_id", name="uq_one_review_per_user"),
        CheckConstraint("rating BETWEEN 1 AND 5", name="ck_review_rating"),
    )


class Show(Base):
    __tablename__ = "shows"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    movie_id: Mapped[int] = mapped_column(ForeignKey("movies.id"), nullable=False, index=True)
    screen_id: Mapped[int] = mapped_column(ForeignKey("screens.id"), nullable=False, index=True)
    start_time: Mapped[datetime] = mapped_column(TZ, nullable=False, index=True)
    end_time: Mapped[datetime] = mapped_column(TZ, nullable=False)
    buffer_end: Mapped[datetime] = mapped_column(TZ, nullable=False)  # end_time + cleaning buffer
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="SCHEDULED")
    __table_args__ = (
        UniqueConstraint("id", "screen_id", name="uq_show_id_screen"),
        CheckConstraint("status IN ('SCHEDULED','COMPLETED','CANCELLED')", name="ck_show_status"),
        CheckConstraint("end_time > start_time", name="ck_show_times"),
        CheckConstraint("buffer_end >= end_time", name="ck_show_buffer"),
        ExcludeConstraint(
            ("screen_id", "="),
            (text("tstzrange(start_time, buffer_end)"), "&&"),
            where=text("status <> 'CANCELLED'"),
            name="shows_no_overlap",
        ),
    )

    movie: Mapped[Movie] = relationship()
    screen: Mapped[Screen] = relationship()


# --------------------------------------------------------------------------- inventory
class ShowSeat(Base):
    """One row per (show, seat). The authoritative record of seat availability."""

    __tablename__ = "show_seats"
    show_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    seat_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    screen_id: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="AVAILABLE")
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    locked_until: Mapped[datetime | None] = mapped_column(TZ)
    booking_id: Mapped[int | None] = mapped_column(ForeignKey("bookings.id"))
    __table_args__ = (
        ForeignKeyConstraint(["show_id", "screen_id"], ["shows.id", "shows.screen_id"]),
        ForeignKeyConstraint(["seat_id", "screen_id"], ["seats.id", "seats.screen_id"]),
        CheckConstraint("status IN ('AVAILABLE','LOCKED','BOOKED')", name="ck_show_seat_status"),
        CheckConstraint("(status = 'AVAILABLE') = (booking_id IS NULL)", name="ck_show_seat_owner"),
        CheckConstraint("(status = 'LOCKED') = (locked_until IS NOT NULL)", name="ck_show_seat_lock"),
        CheckConstraint("price >= 0", name="ck_show_seat_price"),
        Index("ix_show_seats_booking", "booking_id"),
        Index("ix_show_seats_lock_expiry", "locked_until", postgresql_where=text("status = 'LOCKED'")),
    )


# --------------------------------------------------------------------------- booking
class Booking(Base):
    __tablename__ = "bookings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reference: Mapped[str] = mapped_column(String(16), nullable=False, unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    show_id: Mapped[int] = mapped_column(ForeignKey("shows.id"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="PENDING")
    channel: Mapped[str] = mapped_column(String(8), nullable=False, default="ONLINE")
    total_amount: Mapped[int] = mapped_column(Integer, nullable=False)
    lock_token: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(TZ, nullable=False)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=_now())
    confirmed_at: Mapped[datetime | None] = mapped_column(TZ)
    cancelled_at: Mapped[datetime | None] = mapped_column(TZ)
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','CONFIRMED','CANCELLED','EXPIRED')", name="ck_booking_status"
        ),
        CheckConstraint("channel IN ('ONLINE','COUNTER')", name="ck_booking_channel"),
        Index("ix_bookings_pending_expiry", "expires_at", postgresql_where=text("status = 'PENDING'")),
    )

    seats: Mapped[list["BookingSeat"]] = relationship(back_populates="booking")


class BookingSeat(Base):
    __tablename__ = "booking_seats"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id"), nullable=False, index=True)
    show_id: Mapped[int] = mapped_column(Integer, nullable=False)
    seat_id: Mapped[int] = mapped_column(Integer, nullable=False)
    price: Mapped[int] = mapped_column(Integer, nullable=False)  # price actually paid, frozen in time
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    __table_args__ = (
        ForeignKeyConstraint(["show_id", "seat_id"], ["show_seats.show_id", "show_seats.seat_id"]),
        Index("uq_active_booking_seat", "show_id", "seat_id", unique=True, postgresql_where=text("active")),
    )

    booking: Mapped[Booking] = relationship(back_populates="seats")


# --------------------------------------------------------------------------- payments
class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id"), nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    gateway_ref: Mapped[str | None] = mapped_column(String(64))
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="PENDING")
    failure_reason: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(TZ, server_default=_now(), onupdate=_now())
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','SUCCESS','FAILED','REFUNDED')", name="ck_payment_status"
        ),
        Index("uq_payment_gateway_ref", "gateway_ref", unique=True, postgresql_where=text("gateway_ref IS NOT NULL")),
    )


class PaymentEvent(Base):
    """Every gateway callback is recorded once. Replays are ignored (idempotency)."""

    __tablename__ = "payment_events"
    event_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    payment_id: Mapped[int | None] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    received_at: Mapped[datetime] = mapped_column(TZ, server_default=_now())


class Refund(Base):
    __tablename__ = "refunds"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"), nullable=False, index=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id"), nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="PENDING")
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=_now())
    __table_args__ = (
        CheckConstraint("status IN ('PENDING','PROCESSED')", name="ck_refund_status"),
        UniqueConstraint("payment_id", name="uq_one_refund_per_payment"),
    )


# --------------------------------------------------------------------------- entry
class Ticket(Base):
    """One ticket (and QR token) per seat."""

    __tablename__ = "tickets"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id"), nullable=False, index=True)
    show_id: Mapped[int] = mapped_column(Integer, nullable=False)
    seat_id: Mapped[int] = mapped_column(Integer, nullable=False)
    token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="VALID")
    used_at: Mapped[datetime | None] = mapped_column(TZ)
    checked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    __table_args__ = (
        CheckConstraint("status IN ('VALID','USED','CANCELLED')", name="ck_ticket_status"),
        Index(
            "uq_active_ticket_seat", "show_id", "seat_id", unique=True,
            postgresql_where=text("status <> 'CANCELLED'"),
        ),
    )


# --------------------------------------------------------------------------- support / ops
class SupportRequest(Base):
    __tablename__ = "support_requests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    booking_id: Mapped[int | None] = mapped_column(ForeignKey("bookings.id"))
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="OPEN")
    resolution: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=_now())
    __table_args__ = (CheckConstraint("status IN ('OPEN','RESOLVED')", name="ck_support_status"),)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor_user_id: Mapped[int | None] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    entity: Mapped[str] = mapped_column(String(40), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(40), nullable=False)
    detail: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=_now())


class NotificationJob(Base):
    """Transactional outbox: written in the same transaction as the booking, sent later."""

    __tablename__ = "notification_jobs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(TZ, server_default=_now())
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=_now())
    sent_at: Mapped[datetime | None] = mapped_column(TZ)
    __table_args__ = (
        CheckConstraint("status IN ('PENDING','SENT','FAILED')", name="ck_notification_status"),
        Index("ix_notification_due", "next_attempt_at", postgresql_where=text("status = 'PENDING'")),
    )
