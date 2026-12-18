CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY, document_type TEXT NOT NULL, document_number TEXT NOT NULL,
    first_name TEXT NOT NULL, last_name TEXT NOT NULL, email TEXT NOT NULL UNIQUE,
    phone TEXT NOT NULL, password_hash TEXT NOT NULL, status TEXT NOT NULL,
    failed_attempts INTEGER NOT NULL DEFAULT 0, blocked_until BIGINT,
    created_at BIGINT NOT NULL, UNIQUE(document_type, document_number)
);
CREATE TABLE IF NOT EXISTS user_roles (
    user_id TEXT NOT NULL REFERENCES users(id), role TEXT NOT NULL,
    PRIMARY KEY(user_id, role)
);
CREATE TABLE IF NOT EXISTS tokens (
    token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
    kind TEXT NOT NULL, expires_at BIGINT NOT NULL, used_at BIGINT
);
CREATE TABLE IF NOT EXISTS access_log (
    id TEXT PRIMARY KEY, user_id TEXT, email TEXT NOT NULL,
    result TEXT NOT NULL, ip TEXT, created_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS cities (
    id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, department TEXT NOT NULL, shard TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS venues (
    id TEXT PRIMARY KEY, city_id TEXT NOT NULL REFERENCES cities(id),
    name TEXT NOT NULL, address TEXT NOT NULL, capacity INTEGER NOT NULL CHECK(capacity > 0),
    UNIQUE(city_id, name)
);
CREATE TABLE IF NOT EXISTS event_identity (
    id TEXT PRIMARY KEY, city_id TEXT NOT NULL REFERENCES cities(id), UNIQUE(id,city_id)
);
CREATE TABLE IF NOT EXISTS events (
    id TEXT NOT NULL, owner_id TEXT NOT NULL REFERENCES users(id),
    city_id TEXT NOT NULL REFERENCES cities(id), venue_id TEXT NOT NULL REFERENCES venues(id),
    title TEXT NOT NULL, description TEXT NOT NULL, category TEXT NOT NULL,
    starts_at BIGINT NOT NULL, ends_at BIGINT NOT NULL, status TEXT NOT NULL,
    image TEXT NOT NULL, created_at BIGINT NOT NULL, CHECK(ends_at > starts_at),
    PRIMARY KEY(city_id,id), FOREIGN KEY(id,city_id) REFERENCES event_identity(id,city_id)
);
CREATE INDEX IF NOT EXISTS events_city ON events(city_id, status, starts_at);
CREATE TABLE IF NOT EXISTS event_images (
    event_id TEXT PRIMARY KEY REFERENCES event_identity(id),
    content BYTEA NOT NULL,
    version TEXT NOT NULL,
    updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS sections (
    id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES event_identity(id), name TEXT NOT NULL,
    kind TEXT NOT NULL, capacity INTEGER NOT NULL CHECK(capacity > 0),
    rows_count INTEGER NOT NULL, seats_per_row INTEGER NOT NULL,
    price INTEGER NOT NULL CHECK(price >= 0), max_per_order INTEGER NOT NULL CHECK(max_per_order BETWEEN 1 AND 10),
    sale_start BIGINT NOT NULL, sale_end BIGINT NOT NULL, UNIQUE(event_id, name)
);
CREATE TABLE IF NOT EXISTS inventory_identity (
    id TEXT PRIMARY KEY, city_id TEXT NOT NULL REFERENCES cities(id), UNIQUE(id,city_id)
);
CREATE TABLE IF NOT EXISTS inventory (
    id TEXT NOT NULL, event_id TEXT NOT NULL REFERENCES event_identity(id),
    city_id TEXT NOT NULL REFERENCES cities(id), section_id TEXT NOT NULL REFERENCES sections(id),
    label TEXT NOT NULL, status TEXT NOT NULL, reservation_id TEXT, order_id TEXT, expires_at BIGINT,
    PRIMARY KEY(city_id,id), FOREIGN KEY(id,city_id) REFERENCES inventory_identity(id,city_id),
    UNIQUE(city_id,section_id,label)
);
CREATE INDEX IF NOT EXISTS inventory_shard ON inventory(city_id, event_id, section_id, status);
CREATE INDEX IF NOT EXISTS inventory_reservation ON inventory(reservation_id);
CREATE TABLE IF NOT EXISTS reservations (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), event_id TEXT NOT NULL REFERENCES event_identity(id),
    created_at BIGINT NOT NULL, expires_at BIGINT NOT NULL, status TEXT NOT NULL,
    correlation_id TEXT NOT NULL, idempotency_key TEXT NOT NULL, fingerprint TEXT NOT NULL,
    UNIQUE(user_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS reservation_expiry ON reservations(status, expires_at);
CREATE TABLE IF NOT EXISTS reservation_items (
    reservation_id TEXT NOT NULL REFERENCES reservations(id), entry_id TEXT NOT NULL REFERENCES inventory_identity(id),
    price INTEGER NOT NULL, PRIMARY KEY(reservation_id, entry_id)
);
CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), reservation_id TEXT NOT NULL UNIQUE REFERENCES reservations(id),
    event_id TEXT NOT NULL REFERENCES event_identity(id), total INTEGER NOT NULL CHECK(total >= 0), currency TEXT NOT NULL,
    status TEXT NOT NULL, created_at BIGINT NOT NULL, correlation_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS payments (
    id TEXT PRIMARY KEY, order_id TEXT NOT NULL UNIQUE REFERENCES orders(id), amount INTEGER NOT NULL,
    currency TEXT NOT NULL, method TEXT NOT NULL, status TEXT NOT NULL, reference TEXT NOT NULL UNIQUE,
    created_at BIGINT NOT NULL, idempotency_key TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tickets (
    id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id), entry_id TEXT NOT NULL UNIQUE REFERENCES inventory_identity(id),
    event_id TEXT NOT NULL REFERENCES event_identity(id), code TEXT NOT NULL UNIQUE, status TEXT NOT NULL,
    issued_at BIGINT NOT NULL, validated_at BIGINT, UNIQUE(order_id, entry_id)
);
CREATE TABLE IF NOT EXISTS validations (
    id TEXT PRIMARY KEY, ticket_id TEXT, validator_id TEXT NOT NULL REFERENCES users(id),
    event_id TEXT, result TEXT NOT NULL, device TEXT, created_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
    id TEXT PRIMARY KEY, origin TEXT NOT NULL, event_type TEXT NOT NULL, aggregate_id TEXT NOT NULL,
    correlation_id TEXT NOT NULL, payload TEXT NOT NULL, created_at BIGINT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDIENTE', attempts INTEGER NOT NULL DEFAULT 0,
    published_at BIGINT, last_error TEXT, sequence BIGINT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS outbox_pending ON outbox(status, created_at);
CREATE INDEX IF NOT EXISTS outbox_correlation ON outbox(correlation_id);
CREATE TABLE IF NOT EXISTS processed_messages (
    message_id TEXT NOT NULL, consumer TEXT NOT NULL, processed_at BIGINT NOT NULL,
    PRIMARY KEY(message_id, consumer)
);
CREATE TABLE IF NOT EXISTS audit_log (
    id TEXT PRIMARY KEY, origin TEXT NOT NULL, event_type TEXT NOT NULL, aggregate_id TEXT NOT NULL,
    correlation_id TEXT NOT NULL, payload TEXT NOT NULL, created_at BIGINT NOT NULL, sequence BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_correlation ON audit_log(correlation_id, created_at);
CREATE TABLE IF NOT EXISTS notifications (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), source_id TEXT NOT NULL,
    subject TEXT NOT NULL, content TEXT NOT NULL, status TEXT NOT NULL, created_at BIGINT NOT NULL,
    read_at BIGINT, UNIQUE(user_id, source_id)
);
CREATE TABLE IF NOT EXISTS notification_preferences (
    user_id TEXT PRIMARY KEY REFERENCES users(id), in_app INTEGER NOT NULL DEFAULT 1
);
