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
            statement = statement.strip()
            if not statement:
                continue
            partitioned = next((table for table in ("events", "inventory")
                                if statement.startswith(f"CREATE TABLE IF NOT EXISTS {table} (")), None)
            if partitioned and not SQLITE:
                connection.exec_driver_sql(statement + " PARTITION BY LIST (city_id)")
                for city in ("bogota", "medellin", "cali", "barranquilla"):
                    connection.exec_driver_sql(f"CREATE TABLE IF NOT EXISTS {partitioned}_{city} PARTITION OF {partitioned} FOR VALUES IN ('{city}')")
                connection.exec_driver_sql(f"CREATE TABLE IF NOT EXISTS {partitioned}_other PARTITION OF {partitioned} DEFAULT")
            else:
                connection.exec_driver_sql(statement)
