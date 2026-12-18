from contextlib import contextmanager
from pathlib import Path
import time
import uuid

from sqlalchemy import create_engine, event, text

from .config import DATABASE_URL

url = DATABASE_URL
if url.startswith("postgres://"):
    url = "postgresql+psycopg://" + url[len("postgres://"):]
elif url.startswith("postgresql://"):
    url = "postgresql+psycopg://" + url[len("postgresql://"):]

engine = create_engine(url, pool_pre_ping=True)
SQLITE = engine.dialect.name == "sqlite"

if SQLITE:
    @event.listens_for(engine, "connect")
    def configure_sqlite(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=10000")


def now():
    return int(time.time())


def uid():
    return str(uuid.uuid4())


def execute(connection, sql, **params):
    return connection.execute(text(sql), params)


def one(connection, sql, **params):
    row = execute(connection, sql, **params).mappings().first()
    return dict(row) if row else None


def many(connection, sql, **params):
    return [dict(row) for row in execute(connection, sql, **params).mappings()]


@contextmanager
def transaction():
    """Serialize commercial writes across workers, including expiry and validation."""
    with engine.connect() as connection:
        try:
            if SQLITE:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                execute(connection, "SELECT pg_advisory_xact_lock(48160226)")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise


@contextmanager
def read():
    with engine.connect() as connection:
        yield connection


def initialize():
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    with transaction() as connection:
        for statement in schema.split(";"):
            if statement.strip():
                connection.exec_driver_sql(statement)
