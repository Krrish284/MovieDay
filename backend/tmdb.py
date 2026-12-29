"""Fetch real movie data from The Movie Database (TMDB).  https://www.themoviedb.org

Needs a free API key (see README). Both TMDB credential styles work:
  * "API Key (v3 auth)"            -> short 32 character string, sent as ?api_key=
  * "API Read Access Token (v4)"   -> long JWT-looking string, sent as a Bearer header

This product uses the TMDB API but is not endorsed or certified by TMDB.
"""
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from .config import settings

log = logging.getLogger("ticketflow.tmdb")

IST = timezone(timedelta(hours=5, minutes=30))
POSTER_BASE = "https://image.tmdb.org/t/p/w500"

LANGUAGE_NAMES = {
    "en": "English", "hi": "Hindi", "ta": "Tamil", "te": "Telugu", "ml": "Malayalam", "kn": "Kannada", "bn": "Bengali",
    "mr": "Marathi", "pa": "Punjabi", "gu": "Gujarati", "ur": "Urdu", "ja": "Japanese", "ko": "Korean", "zh": "Chinese",
    "fr": "French", "es": "Spanish", "de": "German", "it": "Italian", "pt": "Portuguese", "ru": "Russian", "th": "Thai",
}

# Shows are scheduled in 3.5 hour slots: runtime + 15 min adverts + 30 min cleaning must fit.
MIN_RUNTIME, MAX_RUNTIME = 60, 160


class TmdbError(Exception):
    pass


def _get(path: str, **params) -> dict:
    key = settings.TMDB_API_KEY
    headers = {"Accept": "application/json"}
    if len(key) > 40:  # v4 read access token
        headers["Authorization"] = f"Bearer {key}"
    else:
        params["api_key"] = key
    url = f"{settings.TMDB_BASE_URL}{path}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=15) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise TmdbError("TMDB rejected the API key (401). Check TMDB_API_KEY in your .env file.") from exc
        raise TmdbError(f"TMDB returned HTTP {exc.code} for {path}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TmdbError(f"Could not reach TMDB: {exc}") from exc


def _release_dt(date_str: str | None) -> datetime | None:
    if not date_str:
        return None
    try:
        return datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=IST)
    except ValueError:
        return None


def _hue(tmdb_id: int) -> int:
    return (tmdb_id * 47) % 360  # stable accent colour per movie (used for the 3D screen glow)


def fetch_movies(now_playing: int | None = None, upcoming: int | None = None) -> list[dict]:
    """Return movie dicts ready for seed.py. Raises TmdbError if nothing usable came back."""
    want_now = now_playing if now_playing is not None else settings.TMDB_NOW_PLAYING
    want_up = upcoming if upcoming is not None else settings.TMDB_UPCOMING
    region, lang = settings.TMDB_REGION, settings.TMDB_LANGUAGE

    candidates: list[int] = []

    def collect(path: str, limit: int) -> None:
        got = 0
        for page in (1, 2, 3):
            data = _get(path, region=region, language=lang, page=page)
            for item in data.get("results", []):
                if item["id"] not in candidates and item.get("poster_path"):
                    candidates.append(item["id"])
                    got += 1
            if got >= limit * 2 or page >= data.get("total_pages", 1):  # fetch extra: some get filtered by runtime
                break

    collect("/movie/now_playing", want_now)
    now_ids = list(candidates)
    collect("/movie/upcoming", want_up)

    movies: list[dict] = []
    counts = {"now": 0, "up": 0}
    for tmdb_id in candidates:
        is_now = tmdb_id in now_ids
        if counts["now" if is_now else "up"] >= (want_now if is_now else want_up):
            continue
        d = _get(f"/movie/{tmdb_id}", language=lang)
        runtime = d.get("runtime") or 0
        release = _release_dt(d.get("release_date"))
        if not (MIN_RUNTIME <= runtime <= MAX_RUNTIME) or release is None or not d.get("poster_path"):
            continue
        spoken = d.get("spoken_languages") or []
        code = d.get("original_language", "en")
        language = (spoken[0].get("english_name") if spoken else None) or LANGUAGE_NAMES.get(code, code.upper())
        movies.append(
            {
                "tmdb_id": d["id"],
                "title": d["title"][:200],
                "description": (d.get("overview") or d.get("tagline") or "")[:2000],
                "duration_min": runtime,
                "language": language,
                "genre": " / ".join(g["name"] for g in d.get("genres", [])[:3]),
                "release_date": release,
                "poster_url": POSTER_BASE + d["poster_path"],
                "hue": _hue(d["id"]),
            }
        )
        counts["now" if is_now else "up"] += 1

    if not movies:
        raise TmdbError("TMDB returned no usable movies (all were filtered out).")
    log.info("Fetched %d movies from TMDB (%d now playing, %d upcoming)", len(movies), counts["now"], counts["up"])
    return movies
