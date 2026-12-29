"""Read side: movies, shows and the live seat map. Past shows are never returned."""
from datetime import datetime, timedelta

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.exc import IntegrityError

from .. import cache
from ..config import settings
from ..database import SessionLocal, session_scope
from ..models import Booking, BookingSeat, Movie, Review, Screen, Seat, Show, ShowSeat, Theatre, Ticket, User
from . import audit
from .errors import AppError, now_utc


def _movie_dict(m: Movie, stats: dict) -> dict:
    return {
        "id": m.id,
        "title": m.title,
        "description": m.description,
        "duration_min": m.duration_min,
        "language": m.language,
        "genre": m.genre,
        "release_date": m.release_date.isoformat(),
        "hue": m.hue,
        "poster_url": m.poster_url,
        **stats,
    }


def list_movies(city: str | None = None) -> list[dict]:
    def load():
        now = now_utc()
        with SessionLocal() as s:
            movies = s.scalars(select(Movie).order_by(Movie.release_date.desc(), Movie.id)).all()
            ratings = {
                mid: (float(avg), cnt)
                for mid, avg, cnt in s.execute(select(Review.movie_id, func.avg(Review.rating), func.count()).group_by(Review.movie_id))
            }
            sold = dict(
                s.execute(
                    select(Show.movie_id, func.count(Ticket.id))
                    .join(Ticket, Ticket.show_id == Show.id)
                    .where(Ticket.status != "CANCELLED")
                    .group_by(Show.movie_id)
                ).all()
            )
            show_q = (
                select(Show.movie_id, func.count(func.distinct(Show.id)), func.min(Show.start_time))
                .join(Screen, Screen.id == Show.screen_id)
                .join(Theatre, Theatre.id == Screen.theatre_id)
                .where(Show.start_time > now, Show.status == "SCHEDULED")
                .group_by(Show.movie_id)
            )
            if city:
                show_q = show_q.where(func.lower(Theatre.city) == city.lower())
            upcoming = {mid: (cnt, first) for mid, cnt, first in s.execute(show_q).all()}
        out = []
        for m in movies:
            avg, cnt = ratings.get(m.id, (0.0, 0))
            shows, first = upcoming.get(m.id, (0, None))
            if shows:
                state = "NOW_SHOWING"
            elif m.release_date > now:
                state = "COMING_SOON"
            else:
                state = "NO_SHOWS"
            out.append(
                _movie_dict(
                    m,
                    {
                        "rating": round(avg, 1),
                        "review_count": cnt,
                        "tickets_sold": sold.get(m.id, 0),
                        "upcoming_shows": shows,
                        "next_show": first.isoformat() if first else None,
                        "state": state,
                    },
                )
            )
        return out

    return cache.get_or_set(f"movies:{(city or '').lower()}", 20, load)


def cities() -> list[str]:
    with SessionLocal() as s:
        return list(s.scalars(select(Theatre.city).distinct().order_by(Theatre.city)))


def _availability_expr(now):
    """A LOCKED seat whose hold has lapsed counts as available even before the sweeper runs."""
    return or_(ShowSeat.status == "AVAILABLE", and_(ShowSeat.status == "LOCKED", ShowSeat.locked_until <= now))


def movie_detail(movie_id: int, city: str | None = None) -> dict:
    now = now_utc()
    with SessionLocal() as s:
        movie = s.get(Movie, movie_id)
        if movie is None:
            raise AppError("NOT_FOUND", "Movie not found.", 404)
        rows = s.execute(
            select(
                Show,
                Screen,
                Theatre,
                func.count().filter(_availability_expr(now)).label("available"),
                func.count().label("total"),
                func.min(ShowSeat.price),
                func.max(ShowSeat.price),
            )
            .join(Screen, Screen.id == Show.screen_id)
            .join(Theatre, Theatre.id == Screen.theatre_id)
            .join(ShowSeat, ShowSeat.show_id == Show.id)
            .where(Show.movie_id == movie_id, Show.start_time > now, Show.status == "SCHEDULED")
            .group_by(Show.id, Screen.id, Theatre.id)
            .order_by(Theatre.name, Show.start_time)
        ).all()
        theatres: dict[int, dict] = {}
        for show, screen, theatre, available, total, pmin, pmax in rows:
            if city and theatre.city.lower() != city.lower():
                continue
            t = theatres.setdefault(theatre.id, {"id": theatre.id, "name": theatre.name, "city": theatre.city, "address": theatre.address, "shows": []})
            t["shows"].append(
                {
                    "id": show.id,
                    "start_time": show.start_time.isoformat(),
                    "end_time": show.end_time.isoformat(),
                    "screen": screen.name,
                    "available": available,
                    "total": total,
                    "price_min": pmin,
                    "price_max": pmax,
                }
            )
        reviews = s.execute(
            select(Review, User.name).join(User, User.id == Review.user_id).where(Review.movie_id == movie_id).order_by(Review.id.desc()).limit(20)
        ).all()
        avg, cnt = s.execute(select(func.avg(Review.rating), func.count()).where(Review.movie_id == movie_id)).one()
        sold = s.scalar(
            select(func.count(Ticket.id)).join(Show, Show.id == Ticket.show_id).where(Show.movie_id == movie_id, Ticket.status != "CANCELLED")
        )
        return {
            **_movie_dict(movie, {"rating": round(float(avg or 0), 1), "review_count": cnt, "tickets_sold": sold}),
            "theatres": list(theatres.values()),
            "reviews": [
                {"id": r.id, "name": name.split(" ")[0], "rating": r.rating, "comment": r.comment, "created_at": r.created_at.isoformat()}
                for r, name in reviews
            ],
        }


def add_review(user: User, movie_id: int, rating: int, comment: str) -> dict:
    if not 1 <= rating <= 5:
        raise AppError("BAD_RATING", "Rating must be between 1 and 5.")
    comment = (comment or "").strip()[:1000]
    with session_scope() as s:
        if s.get(Movie, movie_id) is None:
            raise AppError("NOT_FOUND", "Movie not found.", 404)
        watched = s.scalar(
            select(func.count()).select_from(Booking).join(Show, Show.id == Booking.show_id).where(
                Booking.user_id == user.id, Booking.status == "CONFIRMED", Show.movie_id == movie_id
            )
        )
        if not watched:
            raise AppError("NOT_WATCHED", "Only customers with a booking for this movie can review it.", 403)
        existing = s.scalar(select(Review).where(Review.movie_id == movie_id, Review.user_id == user.id))
        if existing:
            existing.rating, existing.comment = rating, comment
        else:
            s.add(Review(movie_id=movie_id, user_id=user.id, rating=rating, comment=comment))
    cache.invalidate("movies")
    return {"ok": True}


def show_detail(show_id: int) -> dict:
    """Everything the seat map and the 3D auditorium need, in one response."""
    now = now_utc()
    with SessionLocal() as s:
        show = s.get(Show, show_id)
        if show is None or show.status != "SCHEDULED":
            raise AppError("SHOW_NOT_FOUND", "This show is not available.", 404)
        movie = s.get(Movie, show.movie_id)
        screen = s.get(Screen, show.screen_id)
        theatre = s.get(Theatre, screen.theatre_id)
        rows = s.execute(
            select(Seat, ShowSeat)
            .join(ShowSeat, and_(ShowSeat.seat_id == Seat.id, ShowSeat.show_id == show_id))
            .order_by(Seat.row_index, Seat.seat_number)
        ).all()
        seats = []
        for seat, ss in rows:
            status = ss.status
            if status == "LOCKED" and ss.locked_until <= now:
                status = "AVAILABLE"
            seats.append(
                {
                    "id": seat.id,
                    "row": seat.row_label,
                    "number": seat.seat_number,
                    "row_index": seat.row_index,
                    "category": seat.category,
                    "price": ss.price,
                    "status": status,
                }
            )
        return {
            "id": show.id,
            "start_time": show.start_time.isoformat(),
            "end_time": show.end_time.isoformat(),
            "started": show.start_time <= now,
            "movie": {"id": movie.id, "title": movie.title, "duration_min": movie.duration_min, "language": movie.language, "genre": movie.genre, "hue": movie.hue},
            "theatre": {"id": theatre.id, "name": theatre.name, "city": theatre.city, "address": theatre.address},
            "screen": {
                "id": screen.id,
                "name": screen.name,
                "screen_width_m": screen.screen_width_m,
                "screen_height_m": screen.screen_height_m,
                "screen_bottom_m": screen.screen_bottom_m,
                "first_row_distance_m": screen.first_row_distance_m,
                "row_spacing_m": screen.row_spacing_m,
                "seat_spacing_m": screen.seat_spacing_m,
                "rake_rise_m": screen.rake_rise_m,
                "aisle_after_col": screen.aisle_after_col,
                "aisle_width_m": screen.aisle_width_m,
            },
            "seats": seats,
            "hold_seconds": settings.HOLD_SECONDS,
        }


# ------------------------------------------------------------------------------- theatre admin
def create_show(user: User, movie_id: int, screen_id: int, start_time: datetime, prices: dict[str, int] | None) -> dict:
    prices = prices or {}
    if start_time.tzinfo is None:
        raise AppError("BAD_TIME", "Start time must include a timezone.")
    if start_time <= now_utc():
        raise AppError("PAST_SHOW", "A show cannot be scheduled in the past.")
    with session_scope() as s:
        screen = s.get(Screen, screen_id)
        if screen is None or (user.role != "admin" and screen.theatre_id != user.theatre_id):
            raise AppError("FORBIDDEN", "That screen does not belong to your theatre.", 403)
        movie = s.get(Movie, movie_id)
        if movie is None:
            raise AppError("NOT_FOUND", "Movie not found.", 404)
        screen_name = screen.name  # read now: after a failed flush the session is rolled back
        end = start_time + timedelta(minutes=movie.duration_min + settings.ADS_MINUTES)
        show = Show(
            movie_id=movie_id,
            screen_id=screen_id,
            start_time=start_time,
            end_time=end,
            buffer_end=end + timedelta(minutes=settings.SHOW_BUFFER_MINUTES),
        )
        s.add(show)
        try:
            s.flush()  # the exclusion constraint rejects overlaps right here
        except IntegrityError as exc:
            if "shows_no_overlap" in str(exc.orig):
                raise AppError("SCREEN_BUSY", f"{screen_name} is already scheduled at that time (shows need a {settings.SHOW_BUFFER_MINUTES} minute cleaning gap).", 409)
            raise
        seats = s.scalars(select(Seat).where(Seat.screen_id == screen_id)).all()
        s.add_all(
            ShowSeat(show_id=show.id, seat_id=seat.id, screen_id=screen_id, price=int(prices.get(seat.category, seat.base_price)))
            for seat in seats
        )
        audit.log(s, user.id, "show.created", "show", show.id, movie=movie.title, screen=screen.name, start=start_time.isoformat())
        out = {"id": show.id, "start_time": show.start_time.isoformat(), "end_time": end.isoformat()}
    cache.invalidate("movies")
    return out


def theatre_dashboard(user: User) -> dict:
    now = now_utc()
    with SessionLocal() as s:
        theatre = s.get(Theatre, user.theatre_id)
        screens = s.scalars(select(Screen).where(Screen.theatre_id == theatre.id).order_by(Screen.name)).all()
        shows = s.execute(
            select(
                Show,
                Movie.title,
                Screen.name,
                func.count().filter(ShowSeat.status == "BOOKED"),
                func.count().filter(and_(ShowSeat.status == "LOCKED", ShowSeat.locked_until > now)),
                func.count(),
                func.coalesce(func.sum(case((ShowSeat.status == "BOOKED", ShowSeat.price), else_=0)), 0),
            )
            .join(Movie, Movie.id == Show.movie_id)
            .join(Screen, Screen.id == Show.screen_id)
            .join(ShowSeat, ShowSeat.show_id == Show.id)
            .where(Screen.theatre_id == theatre.id, Show.start_time > now - timedelta(hours=6), Show.status == "SCHEDULED")
            .group_by(Show.id, Movie.title, Screen.name)
            .order_by(Show.start_time)
            .limit(60)
        ).all()
        movies = s.execute(select(Movie.id, Movie.title, Movie.duration_min).order_by(Movie.title)).all()
        return {
            "theatre": {"id": theatre.id, "name": theatre.name, "city": theatre.city},
            "screens": [{"id": sc.id, "name": sc.name} for sc in screens],
            "movies": [{"id": i, "title": t, "duration_min": d} for i, t, d in movies],
            "shows": [
                {
                    "id": sh.id,
                    "movie": title,
                    "screen": screen,
                    "start_time": sh.start_time.isoformat(),
                    "booked": booked,
                    "held": held,
                    "total": total,
                    "revenue": int(revenue),
                }
                for sh, title, screen, booked, held, total, revenue in shows
            ],
        }
