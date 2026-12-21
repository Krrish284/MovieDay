"""MovieDay local UI preview. Mock data only; no database, Redis, or payments."""
from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit, parse_qs
import json
import sys
import time

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"
NOW = datetime.now(timezone.utc)
MOVIES = [
    ("Neon Monsoon", "Sci-Fi / Thriller", "English", 128, 12),
    ("The Last Lighthouse Keeper", "Drama / Mystery", "English", 112, 205),
    ("Chai & Chaos", "Comedy", "Hindi", 138, 32),
    ("Orbit Heist", "Action / Sci-Fi", "English", 146, 265),
    ("Paper Kites over Delhi", "Family / Drama", "Hindi", 119, 345),
    ("Midnight Ragas", "Musical / Drama", "Hindi", 124, 285),
    ("Echoes of Tomorrow", "Sci-Fi", "English", 131, 170),
]
THEATRES = [
    dict(id=1, name="Galaxy Cinemas", city="Delhi", address="Connaught Place, New Delhi"),
    dict(id=2, name="Starlight Multiplex", city="Delhi", address="Saket, New Delhi"),
    dict(id=3, name="Marine Drive Picturehouse", city="Mumbai", address="Marine Drive, Mumbai"),
]
SCREEN = dict(name="Screen 1", aisle_after_col=7, screen_width_m=13,
              screen_height_m=5.46, screen_bottom_m=1.4,
              first_row_distance_m=5.85, seat_spacing_m=.62,
              aisle_width_m=1.3, row_spacing_m=1.05, rake_rise_m=.22)
movies = {}
shows = {}
holds = {}
lock = Lock()
for i, (title, genre, language, duration, hue) in enumerate(MOVIES, 1):
    upcoming = i == len(MOVIES)
    movies[i] = dict(id=i, title=title, genre=genre, language=language,
                     duration_min=duration, hue=hue,
                     state="COMING_SOON" if upcoming else "NOW_SHOWING",
                     release_date=(NOW + timedelta(days=14 if upcoming else -7)).isoformat(),
                     upcoming_shows=0 if upcoming else 6,
                     rating=0 if upcoming else 4.2, review_count=0 if upcoming else 1,
                     tickets_sold=0 if upcoming else 120 * i,
                     description="Fictional movie for the MovieDay interface preview.")
    if upcoming:
        continue
    for t in THEATRES:
        for slot in range(2):
            sid = i * 100 + t["id"] * 10 + slot
            seats = []
            for r in range(10):
                cat, price = (("ECONOMY", 150) if r < 2 else
                              ("STANDARD", 250) if r < 8 else
                              ("PREMIUM", 350) if r == 8 else ("RECLINER", 600))
                for c in range(1, 15):
                    n = r * 14 + c
                    seats.append(dict(id=n, row=chr(65+r), row_index=r, number=c,
                                      category=cat, price=price,
                                      status="BOOKED" if n % 11 == 0 else
                                      "LOCKED" if n % 17 == 0 else "AVAILABLE"))
            shows[sid] = dict(id=sid, movie=movies[i], theatre=t, screen=SCREEN,
                              started=False, start_time=(NOW + timedelta(hours=3+slot*4)).isoformat(),
                              seats=seats)


class Preview(SimpleHTTPRequestHandler):
    def reply(self, data, status=200):
        payload = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def expired(self):
        for bid, hold in list(holds.items()):
            if hold["expires"] <= time.monotonic():
                del holds[bid]

    def show_data(self, sid):
        show = shows[sid]
        held = {seat for h in holds.values() if h["show_id"] == sid for seat in h["seat_ids"]}
        return dict(show, seats=[dict(s, status="LOCKED") if s["id"] in held else s
                                 for s in show["seats"]])

    def do_GET(self):
        p = urlsplit(self.path)
        path = p.path
        if path.startswith("/ws/"):
            self.send_error(503, "Live updates are disabled in preview mode")
            return
        if not path.startswith("/api/"):
            return super().do_GET()
        city = parse_qs(p.query).get("city", [""])[0]
        with lock:
            self.expired()
            if path == "/api/cities":
                return self.reply(["Delhi", "Mumbai"])
            if path == "/api/movies":
                return self.reply(list(movies.values()))
            if path.startswith("/api/movies/"):
                movie = movies.get(int(path.split("/")[-1])) if path.split("/")[-1].isdigit() else None
                if movie:
                    theatres = []
                    for t in THEATRES:
                        if city and city != t["city"]:
                            continue
                        options = []
                        for sid, s in shows.items():
                            if s["movie"]["id"] != movie["id"] or s["theatre"]["id"] != t["id"]:
                                continue
                            seats = self.show_data(sid)["seats"]
                            options.append(dict(id=sid, screen=SCREEN["name"], start_time=s["start_time"],
                                                available=sum(x["status"] == "AVAILABLE" for x in seats),
                                                total=len(seats), price_min=150))
                        if options:
                            theatres.append(dict(t, shows=options))
                    reviews = [] if movie["state"] == "COMING_SOON" else [
                        dict(name="Demo viewer", rating=4, created_at=NOW.isoformat(),
                             comment="Sample review for the interface.")]
                    return self.reply(dict(movie, theatres=theatres, reviews=reviews))
            if path.startswith("/api/shows/") and path.split("/")[-1].isdigit():
                sid = int(path.split("/")[-1])
                if sid in shows:
                    return self.reply(self.show_data(sid))
            if path in ("/api/bookings", "/api/support"):
                return self.reply([])
            return self.reply({"detail": "This endpoint is not available in UI preview mode."}, 404)

    def do_POST(self):
        path = urlsplit(self.path).path
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 <= length <= 16384:
                return self.reply({"detail": "Request too large."}, 413)
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError()
        except (ValueError, TypeError):
            return self.reply({"detail": "Invalid request."}, 400)
        if path == "/api/auth/login":
            if body.get("email") in ("customer@MovieDay.dev", "customer2@MovieDay.dev") and body.get("password") == "password123":
                return self.reply(dict(token="ui-preview-only", user=dict(
                    id=1, name="Preview Customer", email=body["email"], role="customer")))
            return self.reply({"detail": "Use customer@MovieDay.dev / password123 for preview."}, 401)
        with lock:
            self.expired()
            if path == "/api/bookings":
                if self.headers.get("Authorization") != "Bearer ui-preview-only":
                    return self.reply({"detail": "Sign in with the demo account first."}, 401)
                sid, ids = body.get("show_id"), body.get("seat_ids")
                if not isinstance(sid, int) or not isinstance(ids, list) or not all(isinstance(x, int) for x in ids) or sid not in shows or not 1 <= len(ids) <= 6 or len(set(ids)) != len(ids):
                    return self.reply({"detail": "Choose up to six valid seats."}, 400)
                available = {s["id"]: s["price"] for s in self.show_data(sid)["seats"] if s["status"] == "AVAILABLE"}
                if not all(i in available for i in ids):
                    return self.reply({"detail": "Seats unavailable.", "code": "SEATS_UNAVAILABLE"}, 409)
                bid = str(time.time_ns())
                h = dict(id=bid, show_id=sid, seat_ids=ids, hold_seconds=300,
                         total_amount=sum(available[x] for x in ids))
                holds[bid] = dict(h, expires=time.monotonic() + 300)
                return self.reply(h)
            if path.startswith("/api/bookings/") and path.endswith("/cancel"):
                holds.pop(path.split("/")[3], None)
                return self.reply({"status": "CANCELLED"})
        return self.reply({"detail": "UI preview only. No real payments, bookings, or other writes are performed."}, 503)


if __name__ == "__main__":
    if not (FRONTEND / "index.html").is_file():
        sys.exit("Place preview_MovieDay.py next to the frontend folder in the MovieDay project root.")
    print("MovieDay UI preview: http://127.0.0.1:8080")
    print("Mock data only. Real payments and WebSocket updates are disabled. Ctrl+C to stop.")
    try:
        with ThreadingHTTPServer(("127.0.0.1", 8080), partial(Preview, directory=str(FRONTEND))) as server:
            server.serve_forever()
    except KeyboardInterrupt:
        print("\nPreview stopped.")
