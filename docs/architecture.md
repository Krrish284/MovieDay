# MovieDay architecture

```mermaid
flowchart LR
  C[Customer app] & T[Theatre app] & A[Admin app] & G[Gate scanner] -->|REST + JWT| API
  C & T -.->|WebSocket seat feed| API
  subgraph API[FastAPI modular monolith]
    direction TB
    auth[auth] --- catalog[movies / shows] --- inv[booking + inventory] --- pay[payment] --- tick[tickets] --- ops[admin / support]
  end
  API --> R[(Redis: seat locks, pub/sub, cache, rate limit)]
  API --> P[(PostgreSQL: source of truth)]
  API <-->|signed webhooks| GW[Payment gateway]
  W[Workers: expiry, notifications, reconciliation] --> P
```

Decisions: **modular monolith** (one deployable, clean module boundaries, easy to split later) · **PostgreSQL is the source of truth, Redis only accelerates** · one authoritative inventory used by online *and* counter sales.

## Seat lifecycle
`AVAILABLE → LOCKED (5 min, Redis TTL + show_seats.locked_until) → BOOKED`, or back to `AVAILABLE` on expiry/cancel. Expired holds are released by a sweeper *and* lazily by the next person who asks for the seat, so correctness never depends on the sweeper running.

## Your five design questions - how each is solved
| Question | Answer in code |
|---|---|
| How long is a seat locked, and how is it released? | 5 min (`HOLD_SECONDS`). Redis key TTL + DB `locked_until`; sweeper + lazy release. |
| Two systems (online / theatre) disagree? | There is one inventory (`show_seats`). Theatre counter sales call the same `reserve()` code. |
| Money taken but booking not confirmed? | `bookings.id` ties payment to seats. Confirmation is one DB transaction (payment success **and** valid hold). Otherwise: refund (compensating transaction). Lost responses: webhook → reconciliation. |
| Same ticket at two gates? | One atomic `UPDATE tickets … WHERE status='VALID' RETURNING`. Exactly one scanner gets a row. |
| 1,000 people want seat A7? | Redis atomic all-or-nothing lock → DB row lock → unique index. Tested with 50 threads in 3 configurations. |

## Failure scenarios (all covered by tests)
| Situation | Result |
|---|---|
| Redis down / flushed | DB layers still prevent double booking (`LOCK_BACKEND=none` test) |
| Customer closes browser | Hold expires, seats freed |
| Double-click on Pay | Same `Idempotency-Key` → one charge |
| Duplicate webhook | `payment_events.event_id` recorded once |
| Card charged, response lost | Webhook confirms; else reconciliation job |
| Payment after hold expiry | Refunded, no ticket |
| 5 seats chosen, 1 taken | None held; user told which seat |
| Two shows overlap on a screen | Rejected by an exclusion constraint |
| Seat from another screen attached to a show | Rejected by composite foreign keys |
| Ticket scanned twice | Second scan denied |

## Security
bcrypt password hashes · JWT with role checks on every staff route · only customers can self-register · rate limits on login/register/reserve/pay · signed payment webhooks · random 192-bit ticket tokens (QR contains no personal data) · all user text HTML-escaped in the UI · CSP and security headers · customers can only read their own bookings.
