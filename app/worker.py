"""Kafka projection consumer process for the containerized profile."""
import logging
import time

from .db import initialize
from .messaging import kafka_consumer

logging.basicConfig(level=logging.INFO)
initialize()
while True:
    try:
        kafka_consumer()
    except Exception:
        logging.exception("Kafka consumer stopped, retrying")
        time.sleep(5)
