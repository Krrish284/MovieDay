-- MovieDay schema (generated from backend/models.py by `python -m backend.manage schema`)
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE audit_logs (
	id SERIAL NOT NULL, 
	actor_user_id INTEGER, 
	action VARCHAR(60) NOT NULL, 
	entity VARCHAR(40) NOT NULL, 
	entity_id VARCHAR(40) NOT NULL, 
	detail JSON NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_audit_logs_action ON audit_logs (action);

CREATE TABLE movies (
	id SERIAL NOT NULL, 
	title VARCHAR(200) NOT NULL, 
	description TEXT NOT NULL, 
	duration_min INTEGER NOT NULL, 
	language VARCHAR(40) NOT NULL, 
	genre VARCHAR(80) NOT NULL, 
	release_date TIMESTAMP WITH TIME ZONE NOT NULL, 
	hue INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_movie_duration CHECK (duration_min > 0)
);

CREATE TABLE payment_events (
	event_id VARCHAR(80) NOT NULL, 
	payment_id INTEGER, 
	payload JSON NOT NULL, 
	received_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (event_id)
);

CREATE TABLE theatres (
	id SERIAL NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	city VARCHAR(80) NOT NULL, 
	address VARCHAR(255) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_theatre_name_city UNIQUE (name, city)
);
CREATE INDEX ix_theatres_city ON theatres (city);

CREATE TABLE screens (
	id SERIAL NOT NULL, 
	theatre_id INTEGER NOT NULL, 
	name VARCHAR(60) NOT NULL, 
	screen_width_m FLOAT NOT NULL, 
	screen_height_m FLOAT NOT NULL, 
	screen_bottom_m FLOAT NOT NULL, 
	first_row_distance_m FLOAT NOT NULL, 
	row_spacing_m FLOAT NOT NULL, 
	seat_spacing_m FLOAT NOT NULL, 
	rake_rise_m FLOAT NOT NULL, 
	aisle_after_col INTEGER NOT NULL, 
	aisle_width_m FLOAT NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_screen_name_per_theatre UNIQUE (theatre_id, name), 
	CONSTRAINT uq_screen_id_theatre UNIQUE (id, theatre_id), 
	FOREIGN KEY(theatre_id) REFERENCES theatres (id)
);
CREATE INDEX ix_screens_theatre_id ON screens (theatre_id);

CREATE TABLE users (
	id SERIAL NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	email VARCHAR(255) NOT NULL, 
	phone VARCHAR(32), 
	password_hash VARCHAR(255) NOT NULL, 
	role VARCHAR(16) NOT NULL, 
	theatre_id INTEGER, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_user_role CHECK (role IN ('customer','theatre','admin','checker')), 
	CONSTRAINT ck_user_theatre_role CHECK ((role IN ('theatre','checker')) = (theatre_id IS NOT NULL)), 
	UNIQUE (email), 
	FOREIGN KEY(theatre_id) REFERENCES theatres (id)
);

CREATE TABLE notification_jobs (
	id SERIAL NOT NULL, 
	user_id INTEGER NOT NULL, 
	kind VARCHAR(40) NOT NULL, 
	payload JSON NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	attempts INTEGER NOT NULL, 
	next_attempt_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	last_error TEXT, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	sent_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_notification_status CHECK (status IN ('PENDING','SENT','FAILED')), 
	FOREIGN KEY(user_id) REFERENCES users (id)
);
CREATE INDEX ix_notification_due ON notification_jobs (next_attempt_at) WHERE status = 'PENDING';

CREATE TABLE reviews (
	id SERIAL NOT NULL, 
	movie_id INTEGER NOT NULL, 
	user_id INTEGER NOT NULL, 
	rating INTEGER NOT NULL, 
	comment TEXT NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_one_review_per_user UNIQUE (movie_id, user_id), 
	CONSTRAINT ck_review_rating CHECK (rating BETWEEN 1 AND 5), 
	FOREIGN KEY(movie_id) REFERENCES movies (id), 
	FOREIGN KEY(user_id) REFERENCES users (id)
);
CREATE INDEX ix_reviews_movie_id ON reviews (movie_id);

CREATE TABLE seats (
	id SERIAL NOT NULL, 
	screen_id INTEGER NOT NULL, 
	row_label VARCHAR(3) NOT NULL, 
	seat_number INTEGER NOT NULL, 
	row_index INTEGER NOT NULL, 
	category VARCHAR(16) NOT NULL, 
	base_price INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_seat_position UNIQUE (screen_id, row_label, seat_number), 
	CONSTRAINT uq_seat_id_screen UNIQUE (id, screen_id), 
	CONSTRAINT ck_seat_category CHECK (category IN ('ECONOMY','STANDARD','PREMIUM','RECLINER')), 
	CONSTRAINT ck_seat_price CHECK (base_price >= 0), 
	FOREIGN KEY(screen_id) REFERENCES screens (id)
);
CREATE INDEX ix_seats_screen_id ON seats (screen_id);

CREATE TABLE shows (
	id SERIAL NOT NULL, 
	movie_id INTEGER NOT NULL, 
	screen_id INTEGER NOT NULL, 
	start_time TIMESTAMP WITH TIME ZONE NOT NULL, 
	end_time TIMESTAMP WITH TIME ZONE NOT NULL, 
	buffer_end TIMESTAMP WITH TIME ZONE NOT NULL, 
	status VARCHAR(12) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_show_id_screen UNIQUE (id, screen_id), 
	CONSTRAINT ck_show_status CHECK (status IN ('SCHEDULED','COMPLETED','CANCELLED')), 
	CONSTRAINT ck_show_times CHECK (end_time > start_time), 
	CONSTRAINT ck_show_buffer CHECK (buffer_end >= end_time), 
	CONSTRAINT shows_no_overlap EXCLUDE USING gist (screen_id WITH =, tstzrange(start_time, buffer_end) WITH &&) WHERE (status <> 'CANCELLED'), 
	FOREIGN KEY(movie_id) REFERENCES movies (id), 
	FOREIGN KEY(screen_id) REFERENCES screens (id)
);
CREATE INDEX ix_shows_movie_id ON shows (movie_id);
CREATE INDEX ix_shows_screen_id ON shows (screen_id);
CREATE INDEX ix_shows_start_time ON shows (start_time);

CREATE TABLE bookings (
	id SERIAL NOT NULL, 
	reference VARCHAR(16) NOT NULL, 
	user_id INTEGER NOT NULL, 
	show_id INTEGER NOT NULL, 
	status VARCHAR(12) NOT NULL, 
	channel VARCHAR(8) NOT NULL, 
	total_amount INTEGER NOT NULL, 
	lock_token VARCHAR(64) NOT NULL, 
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	confirmed_at TIMESTAMP WITH TIME ZONE, 
	cancelled_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_booking_status CHECK (status IN ('PENDING','CONFIRMED','CANCELLED','EXPIRED')), 
	CONSTRAINT ck_booking_channel CHECK (channel IN ('ONLINE','COUNTER')), 
	UNIQUE (reference), 
	FOREIGN KEY(user_id) REFERENCES users (id), 
	FOREIGN KEY(show_id) REFERENCES shows (id)
);
CREATE INDEX ix_bookings_pending_expiry ON bookings (expires_at) WHERE status = 'PENDING';
CREATE INDEX ix_bookings_show_id ON bookings (show_id);
CREATE INDEX ix_bookings_user_id ON bookings (user_id);

CREATE TABLE payments (
	id SERIAL NOT NULL, 
	booking_id INTEGER NOT NULL, 
	idempotency_key VARCHAR(80) NOT NULL, 
	gateway_ref VARCHAR(64), 
	amount INTEGER NOT NULL, 
	method VARCHAR(16) NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	failure_reason VARCHAR(255), 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_payment_status CHECK (status IN ('PENDING','SUCCESS','FAILED','REFUNDED')), 
	FOREIGN KEY(booking_id) REFERENCES bookings (id), 
	UNIQUE (idempotency_key)
);
CREATE INDEX ix_payments_booking_id ON payments (booking_id);
CREATE UNIQUE INDEX uq_payment_gateway_ref ON payments (gateway_ref) WHERE gateway_ref IS NOT NULL;

CREATE TABLE show_seats (
	show_id INTEGER NOT NULL, 
	seat_id INTEGER NOT NULL, 
	screen_id INTEGER NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	price INTEGER NOT NULL, 
	locked_until TIMESTAMP WITH TIME ZONE, 
	booking_id INTEGER, 
	PRIMARY KEY (show_id, seat_id), 
	FOREIGN KEY(show_id, screen_id) REFERENCES shows (id, screen_id), 
	FOREIGN KEY(seat_id, screen_id) REFERENCES seats (id, screen_id), 
	CONSTRAINT ck_show_seat_status CHECK (status IN ('AVAILABLE','LOCKED','BOOKED')), 
	CONSTRAINT ck_show_seat_owner CHECK ((status = 'AVAILABLE') = (booking_id IS NULL)), 
	CONSTRAINT ck_show_seat_lock CHECK ((status = 'LOCKED') = (locked_until IS NOT NULL)), 
	CONSTRAINT ck_show_seat_price CHECK (price >= 0), 
	FOREIGN KEY(booking_id) REFERENCES bookings (id)
);
CREATE INDEX ix_show_seats_booking ON show_seats (booking_id);
CREATE INDEX ix_show_seats_lock_expiry ON show_seats (locked_until) WHERE status = 'LOCKED';

CREATE TABLE support_requests (
	id SERIAL NOT NULL, 
	user_id INTEGER NOT NULL, 
	booking_id INTEGER, 
	subject VARCHAR(200) NOT NULL, 
	message TEXT NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	resolution TEXT, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_support_status CHECK (status IN ('OPEN','RESOLVED')), 
	FOREIGN KEY(user_id) REFERENCES users (id), 
	FOREIGN KEY(booking_id) REFERENCES bookings (id)
);
CREATE INDEX ix_support_requests_user_id ON support_requests (user_id);

CREATE TABLE tickets (
	id SERIAL NOT NULL, 
	booking_id INTEGER NOT NULL, 
	show_id INTEGER NOT NULL, 
	seat_id INTEGER NOT NULL, 
	token VARCHAR(64) NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	used_at TIMESTAMP WITH TIME ZONE, 
	checked_by INTEGER, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_ticket_status CHECK (status IN ('VALID','USED','CANCELLED')), 
	FOREIGN KEY(booking_id) REFERENCES bookings (id), 
	UNIQUE (token), 
	FOREIGN KEY(checked_by) REFERENCES users (id)
);
CREATE INDEX ix_tickets_booking_id ON tickets (booking_id);
CREATE UNIQUE INDEX uq_active_ticket_seat ON tickets (show_id, seat_id) WHERE status <> 'CANCELLED';

CREATE TABLE booking_seats (
	id SERIAL NOT NULL, 
	booking_id INTEGER NOT NULL, 
	show_id INTEGER NOT NULL, 
	seat_id INTEGER NOT NULL, 
	price INTEGER NOT NULL, 
	active BOOLEAN NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(show_id, seat_id) REFERENCES show_seats (show_id, seat_id), 
	FOREIGN KEY(booking_id) REFERENCES bookings (id)
);
CREATE INDEX ix_booking_seats_booking_id ON booking_seats (booking_id);
CREATE UNIQUE INDEX uq_active_booking_seat ON booking_seats (show_id, seat_id) WHERE active;

CREATE TABLE refunds (
	id SERIAL NOT NULL, 
	payment_id INTEGER NOT NULL, 
	booking_id INTEGER NOT NULL, 
	amount INTEGER NOT NULL, 
	reason VARCHAR(255) NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_refund_status CHECK (status IN ('PENDING','PROCESSED')), 
	CONSTRAINT uq_one_refund_per_payment UNIQUE (payment_id), 
	FOREIGN KEY(payment_id) REFERENCES payments (id), 
	FOREIGN KEY(booking_id) REFERENCES bookings (id)
);
CREATE INDEX ix_refunds_payment_id ON refunds (payment_id);
