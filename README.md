# MovieDay

A concurrent movie-ticket booking platform. Its central promise: **two people can never book the same seat, even if they click at the same instant.**

Stack: Python + FastAPI · PostgreSQL · Redis · WebSockets · vanilla JS + Three.js (3D "view from your seat") · pytest.

## Run it (Windows, no Docker)

1. Install **Python 3.11+** and **PostgreSQL** (you already have it). Redis is *optional*: without it MovieDay uses in-process locks (fine for one laptop). For real Redis on Windows use Memurai or WSL.
2. In PowerShell, from this folder:
   ```powershell
   .\scripts\setup_windows.ps1      # first run creates .env: put YOUR postgres password in DATABASE_URL
   .\scripts\setup_windows.ps1      # second run installs, creates the database + tables, loads demo data
   .\run.bat                        # open http://localhost:8000
   ```
macOS/Linux: `./scripts/run_unix.sh`

### Demo accounts
| Role | Login | Password |
|---|---|---|
| Customer | customer@MovieDay.dev | password123 |
| 2nd customer | customer2@MovieDay.dev | password123 |
| Theatre manager | theatre1@MovieDay.dev | password123 |
| Gate staff | checker1@MovieDay.dev | password123 |
| Admin | admin@MovieDay.dev | admin123 |

**Try this:** sign in as the customer in one browser and customer2 in a private window, open the same show, select the same seats. Hold them in one window and watch them turn orange in the other *without refreshing*. Hover any seat to see the 3D view from it.

## What is built

| Area | Features |
|---|---|
| Customer | register/login, movies around you (city filter, now showing / coming soon), reviews + ratings + tickets sold, live seat map, **3D view from the selected seat**, 5-minute hold with countdown, card/UPI/net-banking payment, QR tickets, cancel + refund, support requests |
| Theatre | dashboard (sold/held/revenue per show), schedule shows (overlap + 30 min cleaning gap enforced by the DB), per-category pricing, cash counter sales from the **same** inventory |
| Gate | scan/paste QR, camera scanning where the browser supports it, single-use entry, wrong-theatre / early / cancelled / already-used rejections |
| Admin | revenue + occupancy, integrity checks, payment reconciliation, anonymised analytics, support inbox, audit trail, system health |
| Platform | REST API, WebSocket live seats (Redis pub/sub across instances), transactional-outbox notifications with retries, rate limiting, cache-aside, JWT + bcrypt + role-based access |

## How double booking is prevented (three layers)
1. **Redis** - one atomic Lua script locks *all* requested seats or none (5-minute TTL). Losers are rejected without touching the database.
2. **PostgreSQL row locks** - `SELECT … FOR UPDATE` in seat-id order, then a status check. This layer alone is sufficient if Redis is down or flushed.
3. **Unique index** `booking_seats(show_id, seat_id) WHERE active` - the database refuses a second active booking for a seat even if application code is wrong.

Payments are safe the same way: an `Idempotency-Key` prevents double charges, every gateway event is recorded once (replays are ignored), and a payment that arrives after the hold expired is **refunded, never ticketed**. A lost gateway response is settled by the signed webhook, or failing that by reconciliation. See `docs/architecture.md`.

## Real movies from TMDB
By default MovieDay seeds invented demo movies. To use real titles, posters, runtimes, genres and release dates from [The Movie Database](https://www.themoviedb.org):
1. Create a free TMDB account, then **Settings → API** and request a key (personal / developer use). Copy the *API Key* or the long *API Read Access Token*.
2. Put it in `.env`: `TMDB_API_KEY=...` (optionally `TMDB_REGION=IN`, `TMDB_NOW_PLAYING=12`, `TMDB_UPCOMING=4`).
3. Rebuild the demo data: `.\.venv\Scripts\python.exe -m backend.manage seed --reset` (this erases existing demo bookings and users, then recreates them).

Movies come from TMDB's *now playing* (for your region) and *upcoming* lists. Films shorter than 60 min or longer than 160 min are skipped because shows are scheduled in 3.5 hour slots. Showtimes, prices and reviews are still MovieDay's own. If the key is missing, wrong, or TMDB is unreachable, seeding falls back to the demo movies and says so.
Movie data and posters: TMDB. This product uses the TMDB API but is not endorsed or certified by TMDB.

## Tests
```powershell
.\.venv\Scripts\python.exe -m pytest tests --ignore=tests\e2e
```
53 tests against **real PostgreSQL**, including: 50 simultaneous customers for one seat (with Redis locks, memory locks and *no* fast-path locks), overlapping multi-seat requests, expiry races, double-click payments, duplicate webhooks, late payments, simultaneous QR scans, DB-level constraint checks, and WebSocket delivery. Set `TEST_DATABASE_URL` to a scratch database (tests wipe it).
`python scripts/race_demo.py` fires 35 simultaneous HTTP requests at one seat against the running server.
`tests/e2e/e2e_smoke.py` is an optional Playwright browser test (`pip install playwright`).

## Layout
```
backend/   config, models, locks (Redis), realtime (WebSocket), services/ (booking, payment, tickets, ...), routers/, workers.py
frontend/  index.html, css/, js/ (views, theatre3d.js), vendor/three.module.min.js (no CDN needed)
database/  schema.sql (generated)      tests/  pytest suite      docs/  design notes
```
Useful: `python -m backend.manage seed --reset` (fresh demo data) · `python -m backend.manage schema` (re-export schema.sql).

## Honest limitations (what is simulated)
- **Payment gateway is a simulator** (`backend/gateway_sim.py`) that behaves like Razorpay/Stripe (idempotency, signed webhooks, lost responses). Swap in a real SDK behind the same functions. Test cards: ending `0000` is declined.
- **Emails are written to `outbox/`** instead of being sent; replace `notifications.deliver()` with SMTP/SES.
- **The 3D auditorium is generated from each screen's stored dimensions** (screen size, row spacing, rake, aisle), not from photos of a real hall. The perspective and "screen fills N° of your view" figures are computed from that geometry.
- Background workers run inside the API process; with several instances they coordinate safely (`SKIP LOCKED`) but you would normally split them out.
- Staff accounts are seeded; there is no password-reset or email-verification flow.
