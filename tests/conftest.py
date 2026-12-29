"""Test fixtures. Tests run against REAL PostgreSQL and (when available) REAL Redis.

    set TEST_DATABASE_URL=postgresql+psycopg://postgres:yourpassword@localhost:5432/ticketflow_test
"""
import os
import tempfile
from datetime import timedelta
from types import SimpleNamespace

os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://postgres@localhost:5432/ticketflow_test"
)
os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")
os.environ["ENABLE_WORKERS"] = "0"
os.environ["SEED_ON_START"] = "0"
os.environ["RATE_LIMIT_ENABLED"] = "0"
os.environ["GATEWAY_WEBHOOK_DELAY"] = "0.2"
os.environ["OUTBOX_DIR"] = tempfile.mkdtemp(prefix="tf_outbox_")

import pytest  # noqa: E402
from sqlalchemy import text  # noqa: E402

from backend import locks  # noqa: E402
from backend.config import settings  # noqa: E402
from backend.database import SessionLocal, engine, session_scope  # noqa: E402
from backend.models import Base, Movie, Screen, Seat, Show, ShowSeat, Theatre, User  # noqa: E402
from backend.redis_client import get_redis, reset_redis  # noqa: E402
from backend.services.errors import now_utc  # noqa: E402

PW_HASH = "$2b$10$abcdefghijklmnopqrstuuK1tR0YyqS0g0P6u0mQ0eU3X2kq0m6b2"  # not a real login; tests build users directly


def pytest_generate_tests(metafunc):
    """Concurrency tests run against every lock backend; the rest use the in-memory one (no Redis needed)."""
    if "lock_backend" in metafunc.fixturenames:
        backends = ["redis", "memory", "none"] if metafunc.module.__name__.endswith("test_concurrency") else ["memory"]
        metafunc.parametrize("lock_backend", backends, indirect=True)


@pytest.fixture(scope="session", autouse=True)
def schema():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    engine.dispose()


@pytest.fixture
def lock_backend(request):
    mode = getattr(request, "param", "memory")
    if mode == "redis":
        client = get_redis()
        if client is None:
            pytest.skip("Redis is not running")
        client.flushdb()
        store = locks.RedisLockStore(client)
    elif mode == "memory":
        store = locks.MemoryLockStore()
    else:
        store = locks.NoLockStore()
    locks.set_lock_store(store)
    yield store
    locks.set_lock_store(None)


def _truncate():
    """Wipe all tables. A straggling background thread from the previous test (e.g. a payment webhook)
    can briefly hold a lock, so retry a few times instead of failing the next test's setup."""
    import time

    from sqlalchemy.exc import OperationalError

    names = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    for attempt in range(6):
        try:
            with engine.begin() as conn:
                conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
            return
        except OperationalError:
            if attempt == 5:
                raise
            time.sleep(0.3 * (attempt + 1))


def make_screen(session, theatre_id, name, rows=3, cols=6):
    screen = Screen(theatre_id=theatre_id, name=name, aisle_after_col=cols // 2)
    session.add(screen)
    session.flush()
    seats = []
    for r in range(rows):
        for c in range(1, cols + 1):
            seat = Seat(
                screen_id=screen.id, row_label=chr(65 + r), seat_number=c, row_index=r,
                category="STANDARD" if r < rows - 1 else "PREMIUM", base_price=200 if r < rows - 1 else 300,
            )
            session.add(seat)
            seats.append(seat)
    session.flush()
    return screen, seats


def make_show(session, movie, screen, seats, start, buffer_min=30, price=None):
    end = start + timedelta(minutes=movie.duration_min + 15)
    show = Show(movie_id=movie.id, screen_id=screen.id, start_time=start, end_time=end, buffer_end=end + timedelta(minutes=buffer_min))
    session.add(show)
    session.flush()
    for seat in seats:
        session.add(ShowSeat(show_id=show.id, seat_id=seat.id, screen_id=screen.id, price=price or seat.base_price))
    session.flush()
    return show


@pytest.fixture
def world(lock_backend):
    _truncate()
    with session_scope() as s:
        t1, t2 = Theatre(name="Alpha", city="Delhi"), Theatre(name="Beta", city="Delhi")
        s.add_all([t1, t2])
        s.flush()
        movie = Movie(title="Test Movie", duration_min=100, release_date=now_utc() - timedelta(days=3))
        s.add(movie)
        s.flush()
        screen1, seats1 = make_screen(s, t1.id, "Screen 1")
        screen2, seats2 = make_screen(s, t1.id, "Screen 2")
        screen3, seats3 = make_screen(s, t2.id, "Hall")
        customers = [User(name=f"Customer {i}", email=f"c{i}@t.dev", password_hash=PW_HASH, role="customer") for i in range(60)]
        theatre_user = User(name="Mgr", email="mgr@t.dev", password_hash=PW_HASH, role="theatre", theatre_id=t1.id)
        other_theatre_user = User(name="Mgr2", email="mgr2@t.dev", password_hash=PW_HASH, role="theatre", theatre_id=t2.id)
        checker = User(name="Gate", email="gate@t.dev", password_hash=PW_HASH, role="checker", theatre_id=t1.id)
        other_checker = User(name="Gate2", email="gate2@t.dev", password_hash=PW_HASH, role="checker", theatre_id=t2.id)
        admin = User(name="Admin", email="admin@t.dev", password_hash=PW_HASH, role="admin")
        s.add_all(customers + [theatre_user, other_theatre_user, checker, other_checker, admin])
        s.flush()
        now = now_utc()
        show = make_show(s, movie, screen1, seats1, now + timedelta(hours=5))
        show_soon = make_show(s, movie, screen2, seats2, now + timedelta(minutes=30))
        show_far = make_show(s, movie, screen3, seats3, now + timedelta(days=2))
        ns = SimpleNamespace(
            movie=movie, t1=t1, t2=t2, screen1=screen1, screen2=screen2, screen3=screen3,
            show=show, show_soon=show_soon, show_far=show_far,
            seats=[x.id for x in seats1], seats2=[x.id for x in seats2], seats3=[x.id for x in seats3],
            customers=customers, theatre_user=theatre_user, other_theatre_user=other_theatre_user,
            checker=checker, other_checker=other_checker, admin=admin,
        )
    yield ns


@pytest.fixture
def fast_hold(monkeypatch):
    monkeypatch.setattr(settings, "HOLD_SECONDS", 1)


def db_rows(sql: str, **params):
    with SessionLocal() as s:
        return s.execute(text(sql), params).all()
