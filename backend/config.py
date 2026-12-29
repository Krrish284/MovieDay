"""Central configuration. Values come from environment variables or a .env file."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_env_file() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file()


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def _float(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


class Settings:
    DATABASE_URL = os.environ.get(
        "DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/ticketflow"
    )
    REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
    # auto: Redis if reachable, otherwise in-process memory (single instance only)
    # redis | memory | none (none = database-only locking, used to prove the DB is the final guard)
    LOCK_BACKEND = os.environ.get("LOCK_BACKEND", "auto")

    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-change-me-please-use-a-long-random-string")
    JWT_EXPIRE_MINUTES = _int("JWT_EXPIRE_MINUTES", 720)

    HOLD_SECONDS = _int("HOLD_SECONDS", 300)  # the 5 minute seat lock
    MAX_SEATS_PER_BOOKING = _int("MAX_SEATS_PER_BOOKING", 6)
    MAX_PENDING_BOOKINGS = _int("MAX_PENDING_BOOKINGS", 3)
    CANCEL_CUTOFF_MINUTES = _int("CANCEL_CUTOFF_MINUTES", 120)
    SHOW_BUFFER_MINUTES = _int("SHOW_BUFFER_MINUTES", 30)  # cleaning gap between shows
    ADS_MINUTES = _int("ADS_MINUTES", 15)
    ENTRY_OPENS_MINUTES = _int("ENTRY_OPENS_MINUTES", 60)  # ticket scan allowed this long before start

    GATEWAY_SECRET = os.environ.get("GATEWAY_SECRET", "mock-gateway-shared-secret")
    GATEWAY_WEBHOOK_DELAY = _float("GATEWAY_WEBHOOK_DELAY", 1.5)
    PENDING_PAYMENT_RECONCILE_AFTER = _int("PENDING_PAYMENT_RECONCILE_AFTER", 60)

    # Real movie data from https://www.themoviedb.org (free key). Empty = use the built-in demo movies.
    TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "").strip()
    TMDB_BASE_URL = os.environ.get("TMDB_BASE_URL", "https://api.themoviedb.org/3").rstrip("/")
    TMDB_REGION = os.environ.get("TMDB_REGION", "IN")  # which country's "now playing" list
    TMDB_LANGUAGE = os.environ.get("TMDB_LANGUAGE", "en-US")
    TMDB_NOW_PLAYING = _int("TMDB_NOW_PLAYING", 12)
    TMDB_UPCOMING = _int("TMDB_UPCOMING", 4)

    ENABLE_WORKERS = os.environ.get("ENABLE_WORKERS", "1") == "1"
    SEED_ON_START = os.environ.get("SEED_ON_START", "1") == "1"
    EXPIRY_SWEEP_SECONDS = _float("EXPIRY_SWEEP_SECONDS", 2.0)
    NOTIFY_POLL_SECONDS = _float("NOTIFY_POLL_SECONDS", 2.0)
    OUTBOX_DIR = Path(os.environ.get("OUTBOX_DIR", str(ROOT / "outbox")))

    RATE_LIMIT_ENABLED = os.environ.get("RATE_LIMIT_ENABLED", "1") == "1"
    DB_POOL_SIZE = _int("DB_POOL_SIZE", 20)
    DB_MAX_OVERFLOW = _int("DB_MAX_OVERFLOW", 60)


settings = Settings()
