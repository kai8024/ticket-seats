"""Kafka projection consumer process for the containerized profile."""
import logging
import signal
import time

from .db import initialize
from .messaging import kafka_consumer

logging.basicConfig(level=logging.INFO)


def shutdown(_signum, _frame):
    raise SystemExit(0)


signal.signal(signal.SIGTERM, shutdown)
initialize()
while True:
    try:
        kafka_consumer()
    except Exception:
        logging.exception("Kafka consumer stopped, retrying")
        time.sleep(5)
