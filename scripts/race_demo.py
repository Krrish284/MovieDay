"""Watch the double-booking protection work.  Needs the server running.

    python scripts/race_demo.py            # 35 simultaneous requests for ONE seat -> exactly 1 wins
"""
import sys
import threading
import uuid

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
N_USERS, N_REQUESTS = 7, 35   # stays under the 40 requests/minute/IP rate limit

movies = httpx.get(f"{BASE}/api/movies").json()
movie = next(m for m in movies if m["upcoming_shows"])
show = httpx.get(f"{BASE}/api/movies/{movie['id']}").json()["theatres"][0]["shows"][0]
seats = httpx.get(f"{BASE}/api/shows/{show['id']}").json()["seats"]
seat = next(s for s in seats if s["status"] == "AVAILABLE")
print(f"Show #{show['id']} ({movie['title']}), seat {seat['row']}{seat['number']}")

tokens = []
for i in range(N_USERS):
    r = httpx.post(f"{BASE}/api/auth/register", json={"name": f"Racer {i}", "email": f"racer{uuid.uuid4().hex[:8]}@example.com", "password": "racepassword"})
    tokens.append(r.json()["token"])

barrier = threading.Barrier(N_REQUESTS)
results = []


def fire(i):
    client = httpx.Client(headers={"Authorization": f"Bearer {tokens[i % N_USERS]}"}, timeout=30)
    barrier.wait()
    r = client.post(f"{BASE}/api/bookings", json={"show_id": show["id"], "seat_ids": [seat["id"]]})
    results.append(r.status_code)


threads = [threading.Thread(target=fire, args=(i,)) for i in range(N_REQUESTS)]
[t.start() for t in threads]
[t.join() for t in threads]
print(f"{N_REQUESTS} simultaneous requests -> {results.count(201)} succeeded (201), {results.count(409)} rejected as already taken (409), {results.count(429)} rate-limited (429)")
print("PASS: exactly one customer got the seat." if results.count(201) == 1 else "FAIL: double booking!")
