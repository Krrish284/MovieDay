"""Demo data: 3 theatres, 5 screens with real seat layouts,
7 fictional movies, and 4 days of shows.

All movie titles are invented.
Run: python -m backend.manage seed [--reset]
"""

import os
import random
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import func, select

from .config import settings
from .database import session_scope
from .models import Movie, Screen, Seat, Show, ShowSeat, Theatre, User
from .security import hash_password

IST = timezone(timedelta(hours=5, minutes=30))

CATEGORY_PRICE = {
    "ECONOMY": 150,
    "STANDARD": 250,
    "PREMIUM": 350,
    "RECLINER": 600,
}

MOVIES = [
    ("Neon Monsoon", "A courier in a rain-soaked future Mumbai discovers the package she carries is alive.", 128, "English", "Sci-Fi / Thriller", 12, -20),
    ("The Last Lighthouse Keeper", "A storm, a secret and one very stubborn keeper on the edge of the world.", 112, "English", "Drama / Mystery", 205, -12),
    ("Chai & Chaos", "Three cousins, one wedding, and a catering order that goes spectacularly wrong.", 138, "Hindi", "Comedy", 32, -9),
    ("Orbit Heist", "The most daring robbery in history takes place 400 km above the Earth.", 146, "English", "Action / Sci-Fi", 265, -5),
    ("Paper Kites over Delhi", "A grandmother, a rooftop and a decades-old kite rivalry that refuses to die.", 119, "Hindi", "Family / Drama", 345, -2),
    ("Midnight Ragas", "A young sitar prodigy is pulled between tradition and a mysterious late-night radio show.", 124, "Hindi", "Musical / Drama", 285, 0),
    ("Echoes of Tomorrow", "A physicist receives voicemails from herself, each one a day further in the future.", 131, "English", "Sci-Fi", 170, 14),
]

THEATRES = [
    ("Galaxy Cinemas", "Delhi", "Connaught Place, New Delhi"),
    ("Starlight Multiplex", "Delhi", "Saket District Centre, New Delhi"),
    ("Marine Drive Picturehouse", "Mumbai", "Marine Drive, Mumbai"),
]

SCREENS = [
    (0, "Screen 1", 10, 14, 7, 13.0),
    (0, "Screen 2 - Recliner", 6, 8, 4, 9.0),
    (1, "Audi 1", 9, 12, 6, 11.0),
    (1, "Audi 2", 8, 10, 5, 10.0),
    (2, "Grand Hall", 11, 16, 8, 14.5),
]


def row_label(i: int) -> str:
    return chr(ord("A") + i)


def category_for(row: int, rows: int, recliner_screen: bool) -> str:
    if recliner_screen:
        return "RECLINER" if row >= rows - 2 else "PREMIUM"

    if row < max(2, rows // 4):
        return "ECONOMY"

    if row >= rows - 2:
        return "RECLINER" if row == rows - 1 else "PREMIUM"

    return "STANDARD"


def build_screen(
    session,
    theatre_id: int,
    name: str,
    rows: int,
    cols: int,
    aisle: int,
    width: float,
) -> Screen:

    screen = Screen(
        theatre_id=theatre_id,
        name=name,
        screen_width_m=width,
        screen_height_m=round(width * 0.42, 2),
        screen_bottom_m=1.4,
        first_row_distance_m=round(width * 0.45, 2),
        row_spacing_m=1.15 if "Recliner" in name else 1.05,
        seat_spacing_m=0.78 if "Recliner" in name else 0.62,
        rake_rise_m=0.22,
        aisle_after_col=aisle,
        aisle_width_m=1.3,
    )

    session.add(screen)
    session.flush()

    recliner = "Recliner" in name

    for r in range(rows):
        cat = category_for(r, rows, recliner)

        for c in range(1, cols + 1):
            session.add(
                Seat(
                    screen_id=screen.id,
                    row_label=row_label(r),
                    seat_number=c,
                    row_index=r,
                    category=cat,
                    base_price=CATEGORY_PRICE[cat],
                )
            )

    session.flush()

    return screen


def seed(reset: bool = False) -> dict:
    from .database import engine
    from .models import Base

    if reset:
        Base.metadata.drop_all(engine)

    Base.metadata.create_all(engine)

    with session_scope() as s:

        if s.scalar(select(func.count()).select_from(Theatre)) > 0:
            return {
                "seeded": False,
                "reason": "database already has data",
            }

        theatres = []

        for name, city, address in THEATRES:
            t = Theatre(
                name=name,
                city=city,
                address=address,
            )

            s.add(t)
            theatres.append(t)

        s.flush()

        # Customer demo password
        pw = hash_password("password123")

        # Secure administrative credentials on Render
        if os.getenv("RENDER") == "true":
            admin_pw = hash_password(os.environ["ADMIN_PASSWORD"])
            staff_pw = hash_password(os.environ["STAFF_PASSWORD"])
        else:
            admin_pw = hash_password("admin123")
            staff_pw = pw

        # Platform administrator
        s.add(
            User(
                name="Platform Admin",
                email="admin@movieday.dev",
                password_hash=admin_pw,
                role="admin",
            )
        )

        # Demo customers
        s.add(
            User(
                name="Demo Customer",
                email="customer@movieday.dev",
                phone="9999900000",
                password_hash=pw,
                role="customer",
            )
        )

        s.add(
            User(
                name="Second Customer",
                email="customer2@movieday.dev",
                phone="9999911111",
                password_hash=pw,
                role="customer",
            )
        )

        # Theatre managers and gate staff
        for i, t in enumerate(theatres, start=1):

            s.add(
                User(
                    name=f"{t.name} Manager",
                    email=f"theatre{i}@movieday.dev",
                    password_hash=staff_pw,
                    role="theatre",
                    theatre_id=t.id,
                )
            )

            s.add(
                User(
                    name=f"{t.name} Gate Staff",
                    email=f"checker{i}@movieday.dev",
                    password_hash=staff_pw,
                    role="checker",
                    theatre_id=t.id,
                )
            )

        # Create movies
        now = datetime.now(timezone.utc)
        movies = []

        for title, desc, dur, lang, genre, hue, release_offset in MOVIES:

            m = Movie(
                title=title,
                description=desc,
                duration_min=dur,
                language=lang,
                genre=genre,
                hue=hue,
                release_date=now + timedelta(days=release_offset),
            )

            s.add(m)
            movies.append(m)

        s.flush()

        # Create screens and seats
        screens = []

        for ti, name, rows, cols, aisle, width in SCREENS:

            screens.append(
                build_screen(
                    s,
                    theatres[ti].id,
                    name,
                    rows,
                    cols,
                    aisle,
                    width,
                )
            )

        # Generate upcoming shows
        rng = random.Random(42)

        slots = [
            time(10, 0),
            time(13, 30),
            time(17, 0),
            time(20, 30),
        ]

        today = datetime.now(IST).date()
        shows_made = 0
        now_local = datetime.now(IST)

        for day in range(0, 4):

            for si, screen in enumerate(screens):

                for slot_i, slot in enumerate(slots):

                    start = datetime.combine(
                        today + timedelta(days=day),
                        slot,
                        tzinfo=IST,
                    )

                    if start <= now_local + timedelta(minutes=20):
                        continue

                    released = [
                        m for m in movies
                        if m.release_date <= start
                    ]

                    if not released:
                        continue

                    movie = released[
                        (si * 3 + slot_i + day) % len(released)
                    ]

                    end = start + timedelta(
                        minutes=movie.duration_min
                        + settings.ADS_MINUTES
                    )

                    show = Show(
                        movie_id=movie.id,
                        screen_id=screen.id,
                        start_time=start,
                        end_time=end,
                        buffer_end=end + timedelta(
                            minutes=settings.SHOW_BUFFER_MINUTES
                        ),
                    )

                    s.add(show)
                    s.flush()

                    weekend_or_evening = slot_i >= 2

                    seats = s.scalars(
                        select(Seat).where(
                            Seat.screen_id == screen.id
                        )
                    ).all()

                    s.add_all(
                        ShowSeat(
                            show_id=show.id,
                            seat_id=seat.id,
                            screen_id=screen.id,
                            price=seat.base_price
                            + (50 if weekend_or_evening else 0),
                        )
                        for seat in seats
                    )

                    shows_made += 1

        return {
            "seeded": True,
            "theatres": len(theatres),
            "screens": len(screens),
            "movies": len(movies),
            "shows": shows_made,
        }