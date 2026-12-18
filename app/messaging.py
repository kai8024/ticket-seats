import json
import logging

from .config import KAFKA_SERVERS
from .db import execute, many, now, one, transaction, uid

logger = logging.getLogger(__name__)
producer = None


def emit(connection, origin, event_type, aggregate_id, correlation_id=None, **payload):
    event_id = uid()
    sequence = one(connection, "SELECT COALESCE(MAX(sequence),0)+1 AS next FROM outbox")["next"]
    execute(connection, """
        INSERT INTO outbox (id, origin, event_type, aggregate_id, correlation_id, payload, created_at, sequence)
        VALUES (:id, :origin, :kind, :aggregate, :correlation, :payload, :date, :sequence)
    """, id=event_id, origin=origin, kind=event_type, aggregate=aggregate_id,
        correlation=correlation_id or event_id, payload=json.dumps(payload), date=now(), sequence=sequence)
    return event_id


NOTIFICATIONS = {
    "CompraConfirmada": ("Compra confirmada", "Tu compra fue confirmada. Ya puedes consultar tus boletas."),
    "PagoRechazado": ("Pago rechazado", "No se completó el pago. Las entradas han sido liberadas."),
    "BoletasEmitidas": ("Tus boletas están listas", "Consulta Mis boletas para ver tus códigos QR."),
    "ReservaVencida": ("Reserva vencida", "Terminó el tiempo de retención de tus entradas."),
    "EventoCancelado": ("Evento cancelado", "El organizador canceló un evento asociado a tu compra."),
    "EventoReprogramado": ("Evento reprogramado", "Consulta el catálogo para conocer la nueva fecha del evento."),
}


def consume(connection, message):
    params = {"id": message["id"], "date": now()}
    if not one(connection, "SELECT message_id FROM processed_messages WHERE message_id=:id AND consumer='auditoria'", **params):
        execute(connection, """
            INSERT INTO audit_log (id, origin, event_type, aggregate_id, correlation_id, payload, created_at, sequence)
            VALUES (:id, :origin, :event_type, :aggregate_id, :correlation_id, :payload, :created_at, :sequence)
            ON CONFLICT(id) DO NOTHING
        """, **{name: message[name] for name in ("id", "origin", "event_type", "aggregate_id", "correlation_id", "payload", "created_at", "sequence")})
        execute(connection, "INSERT INTO processed_messages VALUES (:id, 'auditoria', :date)", **params)
    template = NOTIFICATIONS.get(message["event_type"])
    if template and not one(connection, "SELECT message_id FROM processed_messages WHERE message_id=:id AND consumer='notificaciones'", **params):
        payload = json.loads(message["payload"])
        recipients = payload.get("recipients", [])
        if payload.get("user_id"):
            recipients.append(payload["user_id"])
        for user_id in set(recipients):
            preference = one(connection, "SELECT in_app FROM notification_preferences WHERE user_id=:id", id=user_id)
            if preference is None or preference["in_app"]:
                execute(connection, """
                    INSERT INTO notifications (id, user_id, source_id, subject, content, status, created_at)
                    VALUES (:id, :user, :source, :subject, :content, 'ENTREGADA', :date)
                    ON CONFLICT(user_id, source_id) DO NOTHING
                """, id=uid(), user=user_id, source=message["id"], subject=template[0],
                    content=template[1], date=now())
        execute(connection, "INSERT INTO processed_messages VALUES (:id, 'notificaciones', :date)", **params)


def publish_pending():
    """Durable outbox. Kafka optionally receives at-least-once delivery."""
    global producer
    with transaction() as connection:
        pending = many(connection, "SELECT * FROM outbox WHERE status='PENDIENTE' ORDER BY sequence LIMIT 100")
        for message in pending:
            try:
                with connection.begin_nested():
                    if KAFKA_SERVERS:
                        from kafka import KafkaProducer
                        if producer is None:
                            producer = KafkaProducer(bootstrap_servers=KAFKA_SERVERS, request_timeout_ms=5000,
                                                     max_block_ms=5000, acks="all")
                        producer.send("ticket-seats.events", key=message["aggregate_id"].encode(),
                                      value=json.dumps(message).encode()).get(timeout=5)
                    else:
                        consume(connection, message)
                    execute(connection, "UPDATE outbox SET status='PUBLICADO',published_at=:date,attempts=attempts+1,last_error=NULL WHERE id=:id",
                            date=now(), id=message["id"])
            except Exception as error:
                logger.warning("Error publicando %s: %s", message["id"], type(error).__name__)
                attempts = message["attempts"] + 1
                execute(connection, "UPDATE outbox SET attempts=:attempts,last_error=:error,status=:status WHERE id=:id",
                        attempts=attempts, error=type(error).__name__, status="FALLIDO" if attempts >= 5 else "PENDIENTE", id=message["id"])


def kafka_consumer():
    from kafka import KafkaConsumer
    consumer = KafkaConsumer("ticket-seats.events", bootstrap_servers=KAFKA_SERVERS,
                             group_id="ticket-seats-projections", enable_auto_commit=False,
                             auto_offset_reset="earliest", session_timeout_ms=10000,
                             heartbeat_interval_ms=3000)
    try:
        for record in consumer:
            with transaction() as connection:
                consume(connection, json.loads(record.value))
            consumer.commit()
    finally:
        consumer.close()
