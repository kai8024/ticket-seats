import os
import secrets

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///ticket-seats.db")
JWT_SECRET = os.getenv("JWT_SECRET") or secrets.token_urlsafe(48)
DEMO_MODE = os.getenv("DEMO_MODE", "true").lower() == "true"
RESERVATION_MINUTES = max(1, int(os.getenv("RESERVATION_MINUTES", "10")))
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@ticketseats.local").lower()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
PUBLIC_URL = os.getenv("PUBLIC_URL", os.getenv("RENDER_EXTERNAL_URL", "http://localhost:8000")).rstrip("/")
KAFKA_SERVERS = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "")
