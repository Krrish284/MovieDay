"""Tickets: one random single-use token (QR) per seat, validated atomically at the door."""
import io
import secrets

import qrcode
from sqlalchemy import select, update

from ..config import settings
from ..database import session_scope
from ..models import Booking, Movie, Screen, Seat, Show, Theatre, Ticket, User
from . import audit
from .errors import AppError, now_utc


def issue_tickets(session, booking: Booking, seat_ids: list[int]) -> list[Ticket]:
    tickets = [
        Ticket(
            booking_id=booking.id,
            show_id=booking.show_id,
            seat_id=seat_id,
            token=secrets.token_urlsafe(24),  # 192 bits of randomness - not guessable, reveals nothing
        )
        for seat_id in seat_ids
    ]
    session.add_all(tickets)
    return tickets


def qr_png(token: str) -> bytes:
    img = qrcode.make(token, box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def scan(checker: User, token: str) -> dict:
    """Validate and consume a ticket.

    The pre-checks produce friendly rejection reasons. The actual consumption is ONE atomic
    UPDATE ... WHERE status = 'VALID', so if two scanners read the same QR at the same
    instant, exactly one UPDATE matches a row and the other is told "already used".
    """
    token = (token or "").strip()
    with session_scope() as s:
        row = s.execute(
            select(Ticket, Booking, Show, Movie, Screen, Seat, Theatre)
            .join(Booking, Booking.id == Ticket.booking_id)
            .join(Show, Show.id == Ticket.show_id)
            .join(Movie, Movie.id == Show.movie_id)
            .join(Screen, Screen.id == Show.screen_id)
            .join(Seat, Seat.id == Ticket.seat_id)
            .join(Theatre, Theatre.id == Screen.theatre_id)
            .where(Ticket.token == token)
        ).first()
        if row is None:
            raise AppError("TICKET_NOT_FOUND", "Invalid ticket. This code was not issued by MovieDay.", 404)
        ticket, booking, show, movie, screen, seat, theatre = row
        info = {
            "seat": f"{seat.row_label}{seat.seat_number}",
            "category": seat.category,
            "movie": movie.title,
            "screen": screen.name,
            "theatre": theatre.name,
            "start_time": show.start_time.isoformat(),
            "booking_reference": booking.reference,
        }
        if checker.role != "admin" and checker.theatre_id != theatre.id:
            raise AppError("WRONG_THEATRE", f"This ticket is for {theatre.name}, not your theatre.", 409, ticket=info)
        if ticket.status == "CANCELLED":
            raise AppError("TICKET_CANCELLED", "This ticket was cancelled and refunded.", 409, ticket=info)
        if ticket.status == "USED":
            raise AppError(
                "ALREADY_USED",
                "Entry denied. This ticket has already been used.",
                409,
                ticket=info,
                used_at=ticket.used_at.isoformat() if ticket.used_at else None,
            )
        now = now_utc()
        from datetime import timedelta

        if now < show.start_time - timedelta(minutes=settings.ENTRY_OPENS_MINUTES):
            raise AppError("TOO_EARLY", "Entry has not opened yet for this show.", 409, ticket=info)
        if now > show.end_time:
            raise AppError("SHOW_ENDED", "This show has already ended.", 409, ticket=info)

        consumed = s.execute(
            update(Ticket)
            .where(Ticket.id == ticket.id, Ticket.status == "VALID")
            .values(status="USED", used_at=now, checked_by=checker.id)
            .returning(Ticket.id)
        ).scalar_one_or_none()
        if consumed is None:
            raise AppError("ALREADY_USED", "Entry denied. This ticket has already been used.", 409, ticket=info)
        audit.log(s, checker.id, "ticket.scanned", "ticket", ticket.id, seat=info["seat"], show_id=show.id)
        return {"valid": True, "message": "Entry granted. Enjoy the show!", "ticket": info}
