import csv
import io
import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from .auth import current_user, require
from .db import execute, many, now, one, read, transaction
from .messaging import publish_pending

notifications_router = APIRouter(prefix="/api", tags=["Notificaciones"])
audit_router = APIRouter(prefix="/api", tags=["Reportes y auditoría"])
messaging_router = APIRouter(prefix="/api", tags=["Mensajería"])


class Preferences(BaseModel):
    in_app: bool


@notifications_router.get("/notifications")
def notifications(user=Depends(current_user)):
    with read() as connection:
        return many(connection, "SELECT * FROM notifications WHERE user_id=:user ORDER BY created_at DESC LIMIT 200", user=user["id"])


@notifications_router.post("/notifications/{notification_id}/read")
def mark_read(notification_id: str, user=Depends(current_user)):
    with transaction() as connection:
        execute(connection, "UPDATE notifications SET read_at=:date WHERE id=:id AND user_id=:user AND read_at IS NULL",
                date=now(), id=notification_id, user=user["id"])
    return {"message": "Actualizado."}


@notifications_router.get("/preferences")
def preferences(user=Depends(current_user)):
    with read() as connection:
        pref = one(connection, "SELECT in_app FROM notification_preferences WHERE user_id=:id", id=user["id"])
        return {"in_app": bool(pref["in_app"]) if pref else True}


@notifications_router.put("/preferences")
def save_preferences(data: Preferences, user=Depends(current_user)):
    with transaction() as connection:
        execute(connection, """
            INSERT INTO notification_preferences VALUES (:id,:enabled)
            ON CONFLICT(user_id) DO UPDATE SET in_app=:enabled
        """, id=user["id"], enabled=int(data.in_app))
    return data


def report_data(connection, user, start, end, event_id):
    filters = {"user": user["id"], "admin": int("ADMIN" in user["roles"]), "start": start, "end": end, "event": event_id}
    orders = many(connection, """
        SELECT o.status,COUNT(*) AS quantity,COALESCE(SUM(o.total),0) AS amount FROM orders o
        JOIN events e ON e.id=o.event_id WHERE (:admin=1 OR e.owner_id=:user)
        AND o.created_at BETWEEN :start AND :end AND (:event='' OR o.event_id=:event) GROUP BY o.status
    """, **filters)
    payments = many(connection, """
        SELECT p.status,p.currency,COUNT(*) AS quantity,COALESCE(SUM(p.amount),0) AS amount
        FROM payments p JOIN orders o ON o.id=p.order_id JOIN events e ON e.id=o.event_id
        WHERE (:admin=1 OR e.owner_id=:user) AND p.created_at BETWEEN :start AND :end
        AND (:event='' OR o.event_id=:event) GROUP BY p.status,p.currency
    """, **filters)
    reservations = many(connection, """
        SELECT r.status,COUNT(*) AS quantity FROM reservations r JOIN events e ON e.id=r.event_id
        WHERE (:admin=1 OR e.owner_id=:user) AND r.created_at BETWEEN :start AND :end
        AND (:event='' OR r.event_id=:event) GROUP BY r.status
    """, **filters)
    inventory = many(connection, """
        SELECT i.status,COUNT(*) AS quantity FROM inventory i JOIN events e ON e.id=i.event_id
        WHERE (:admin=1 OR e.owner_id=:user) AND (:event='' OR i.event_id=:event) GROUP BY i.status
    """, **filters)
    shards = many(connection, """
        SELECT c.name,c.shard,COUNT(DISTINCT e.id) AS events,COUNT(i.id) AS entries
        FROM cities c LEFT JOIN events e ON e.city_id=c.id AND (:admin=1 OR e.owner_id=:user)
        LEFT JOIN inventory i ON i.event_id=e.id AND i.city_id=c.id
        GROUP BY c.name,c.shard ORDER BY c.name
    """, **filters)
    return {"orders": orders, "payments": payments, "reservations": reservations, "inventory": inventory,
            "shards": shards, "period": {"start": start, "end": end}, "currency": "COP"}


@audit_router.get("/reports")
def reports(start: int = 0, end: int = 4102444800, event_id: str = "", user=Depends(require("ADMIN", "ORGANIZADOR"))):
    if start > end:
        raise HTTPException(422, "Periodo inválido.")
    with read() as connection:
        return report_data(connection, user, start, end, event_id)


@audit_router.get("/reports/export")
def export(start: int = 0, end: int = 4102444800, event_id: str = "", user=Depends(require("ADMIN", "ORGANIZADOR"))):
    with read() as connection:
        data = report_data(connection, user, start, end, event_id)
    content = io.StringIO()
    writer = csv.writer(content)
    writer.writerow(["dominio", "estado", "cantidad", "importe", "moneda"])
    for domain in ("orders", "payments", "reservations", "inventory"):
        for row in data[domain]:
            writer.writerow([domain, row["status"], row["quantity"], row.get("amount", ""), row.get("currency", "")])
    return StreamingResponse(iter([content.getvalue()]), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=ticket-seats.csv"})


@audit_router.get("/audit")
def audit(correlation_id: str = "", aggregate_id: str = "", _user=Depends(require("ADMIN"))):
    with read() as connection:
        rows = many(connection, """
            SELECT * FROM audit_log WHERE (:correlation='' OR correlation_id=:correlation)
            AND (:aggregate='' OR aggregate_id=:aggregate) ORDER BY sequence LIMIT 500
        """, correlation=correlation_id, aggregate=aggregate_id)
    for row in rows:
        row["payload"] = json.loads(row["payload"])
    return rows


@messaging_router.get("/messaging")
def messaging(_user=Depends(require("ADMIN"))):
    with read() as connection:
        return many(connection, """
            SELECT id,origin,event_type,aggregate_id,correlation_id,status,attempts,created_at,published_at,last_error
            FROM outbox ORDER BY created_at DESC LIMIT 500
        """)


@messaging_router.post("/messaging/{message_id}/retry")
def retry(message_id: str, _user=Depends(require("ADMIN"))):
    with transaction() as connection:
        execute(connection, "UPDATE outbox SET status='PENDIENTE',attempts=0,last_error=NULL WHERE id=:id AND status='FALLIDO'", id=message_id)
    publish_pending()
    return {"message": "Revisión de mensajes pendientes iniciada."}
