# Database design

`theatres 1─* screens 1─* seats` (physical) · `movies` · `shows` (movie × screen × time) · `show_seats` (show × seat: status, price, locked_until) · `bookings 1─* booking_seats` · `bookings 1─* payments 1─1 refunds` · `bookings 1─* tickets` (one QR per seat) · `users` · `reviews` · `support_requests` · `audit_logs` · `notification_jobs` (outbox) · `payment_events` (idempotency).

Key design choices
- **Physical seats are stored once**; per-show availability and *price* live in `show_seats` (composite PK `(show_id, seat_id)`). `booking_seats.price` freezes what was actually paid.
- No derived counts are stored (number of shows, seats available...). They are computed.
- Constraints that protect the business rules: `shows_no_overlap` (GiST exclusion incl. cleaning buffer), composite FKs tying a show's seats to its screen, `uq_active_booking_seat` and `uq_active_ticket_seat` (partial unique indexes), `CHECK`s on every status column and on lock/owner consistency.
- Money is whole rupees (integers).
Full DDL: `database/schema.sql` (generated from `backend/models.py`).
