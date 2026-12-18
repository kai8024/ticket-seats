import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .auth import current_user, owns, require
from .config import RESERVATION_MINUTES
from .db import execute, many, now, one, transaction, uid
from .messaging import emit

router = APIRouter(prefix="/api/reservations", tags=["Reservas"])


class ReservationInput(BaseModel):
    event_id: str
    entry_ids: list[str] = Field(min_length=1, max_length=10)
    idempotency_key: str = Field(min_length=8, max_length=128)


def details(connection, reservation):
    reservation["items"] = many(connection, """
        SELECT ri.entry_id,ri.price,i.label,s.name AS section FROM reservation_items ri
        JOIN inventory i ON i.id=ri.entry_id JOIN sections s ON s.id=i.section_id
        WHERE ri.reservation_id=:id ORDER BY s.name,i.label
    """, id=reservation["id"])
    reservation["total"] = sum(item["price"] for item in reservation["items"])
    return reservation


def release(connection, reservation, state):
    if reservation["status"] != "ACTIVA":
        return
    entries = many(connection, "SELECT id FROM inventory WHERE reservation_id=:id AND status='RESERVADA'", id=reservation["id"])
    execute(connection, """
        UPDATE inventory SET status='DISPONIBLE',reservation_id=NULL,expires_at=NULL
        WHERE reservation_id=:id AND status='RESERVADA'
    """, id=reservation["id"])
    execute(connection, "UPDATE reservations SET status=:state WHERE id=:id", id=reservation["id"], state=state)
    execute(connection, "UPDATE orders SET status=:state WHERE reservation_id=:id AND status='PENDIENTE_PAGO'",
            state="FALLIDA" if state == "FALLIDA" else "CANCELADA", id=reservation["id"])
    emit(connection, "inventario", "EntradasLiberadas", reservation["event_id"], reservation["correlation_id"],
         reservation_id=reservation["id"], entry_ids=[entry["id"] for entry in entries])
    emit(connection, "reservas", {"VENCIDA": "ReservaVencida", "CANCELADA": "ReservaCancelada", "FALLIDA": "ReservaFallida"}[state],
         reservation["id"], reservation["correlation_id"], user_id=reservation["user_id"], status=state)


def expire(connection):
    expired = many(connection, "SELECT * FROM reservations WHERE status='ACTIVA' AND expires_at<=:date", date=now())
    for reservation in expired:
        release(connection, reservation, "VENCIDA")


@router.post("", status_code=201)
def reserve(data: ReservationInput, user=Depends(require("COMPRADOR", "ADMIN"))):
    entry_ids = sorted(set(data.entry_ids))
    if len(entry_ids) != len(data.entry_ids):
        raise HTTPException(422, "Selecciona entradas distintas.")
    fingerprint = hashlib.sha256(json.dumps([data.event_id, entry_ids]).encode()).hexdigest()
    with transaction() as connection:
        expire(connection)
        previous = one(connection, "SELECT * FROM reservations WHERE user_id=:user AND idempotency_key=:key",
                       user=user["id"], key=data.idempotency_key)
        if previous:
            if previous["fingerprint"] != fingerprint:
                raise HTTPException(409, "La clave ya se utilizó para una selección diferente.")
            return details(connection, previous)
        event = one(connection, "SELECT * FROM events WHERE id=:id", id=data.event_id)
        if not event or event["status"] not in ("PUBLICADO", "EN_VENTA") or event["starts_at"] <= now():
            raise HTTPException(409, "El evento no está en venta.")
        entries = []
        section_counts = {}
        for entry_id in entry_ids:
            entry = one(connection, """
                SELECT i.*,s.price,s.max_per_order,s.sale_start,s.sale_end FROM inventory i
                JOIN sections s ON s.id=i.section_id WHERE i.id=:id AND i.event_id=:event AND i.city_id=:city
            """, id=entry_id, event=data.event_id, city=event["city_id"])
            if not entry or entry["status"] != "DISPONIBLE" or not entry["sale_start"] <= now() < entry["sale_end"]:
                raise HTTPException(409, "Una o más entradas ya no están disponibles. Actualiza la selección.")
            section_counts[entry["section_id"]] = section_counts.get(entry["section_id"], 0) + 1
            if section_counts[entry["section_id"]] > entry["max_per_order"]:
                raise HTTPException(422, "Superaste el máximo de entradas por localidad.")
            entries.append(entry)
        reservation_id, correlation = uid(), uid()
        created = now()
        expires = min(created + RESERVATION_MINUTES * 60, min(entry["sale_end"] for entry in entries))
        execute(connection, """
            INSERT INTO reservations (id,user_id,event_id,created_at,expires_at,status,correlation_id,idempotency_key,fingerprint)
            VALUES (:id,:user,:event,:created,:expires,'ACTIVA',:correlation,:key,:fingerprint)
        """, id=reservation_id, user=user["id"], event=data.event_id, created=created, expires=expires,
            correlation=correlation, key=data.idempotency_key, fingerprint=fingerprint)
        for entry in entries:
            execute(connection, "INSERT INTO reservation_items VALUES (:reservation,:entry,:price)",
                    reservation=reservation_id, entry=entry["id"], price=entry["price"])
            update = execute(connection, """
                UPDATE inventory SET status='RESERVADA',reservation_id=:reservation,expires_at=:expires
                WHERE id=:id AND status='DISPONIBLE'
            """, reservation=reservation_id, expires=expires, id=entry["id"])
            if update.rowcount != 1:
                raise HTTPException(409, "Otra compra obtuvo la entrada.")
        emit(connection, "reservas", "ReservaCreada", reservation_id, correlation, user_id=user["id"], event_id=data.event_id, expires_at=expires)
        emit(connection, "inventario", "EntradasReservadas", data.event_id, correlation, reservation_id=reservation_id,
             entry_ids=entry_ids)
        return details(connection, one(connection, "SELECT * FROM reservations WHERE id=:id", id=reservation_id))


@router.get("")
def list_reservations(user=Depends(current_user)):
    with transaction() as connection:
        expire(connection)
        return [details(connection, row) for row in many(connection, "SELECT * FROM reservations WHERE user_id=:id ORDER BY created_at DESC", id=user["id"])]


@router.get("/{reservation_id}")
def get_reservation(reservation_id: str, user=Depends(current_user)):
    with transaction() as connection:
        expire(connection)
        reservation = one(connection, "SELECT * FROM reservations WHERE id=:id", id=reservation_id)
        if not reservation:
            raise HTTPException(404, "Reserva no encontrada.")
        owns(user, reservation["user_id"])
        return details(connection, reservation)


@router.post("/{reservation_id}/cancel")
def cancel(reservation_id: str, user=Depends(current_user)):
    with transaction() as connection:
        expire(connection)
        reservation = one(connection, "SELECT * FROM reservations WHERE id=:id", id=reservation_id)
        if not reservation:
            raise HTTPException(404, "Reserva no encontrada.")
        owns(user, reservation["user_id"])
        if reservation["status"] == "CONFIRMADA":
            raise HTTPException(409, "La compra ya está confirmada.")
        release(connection, reservation, "CANCELADA")
        return details(connection, one(connection, "SELECT * FROM reservations WHERE id=:id", id=reservation_id))
