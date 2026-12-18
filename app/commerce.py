import io
import secrets
from typing import Literal

import qrcode
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .auth import current_user, owns, require
from .config import DEMO_MODE
from .db import execute, many, now, one, read, transaction, uid
from .messaging import emit
from .reservations import expire, release

router = APIRouter(prefix="/api", tags=["Órdenes, pagos y boletas"])


class OrderInput(BaseModel):
    reservation_id: str


class PaymentInput(BaseModel):
    method: Literal["TARJETA", "PSE", "NEQUI"]
    idempotency_key: str = Field(min_length=8, max_length=128)
    outcome: Literal["approved", "declined"] = "approved"


class ValidationInput(BaseModel):
    code: str = Field(min_length=3, max_length=200)
    event_id: str
    device: str = Field(default="web", max_length=100)


def order_view(connection, order):
    order["items"] = many(connection, """
        SELECT ri.entry_id,ri.price,i.label,s.name as section FROM reservation_items ri
        JOIN inventory i ON i.id=ri.entry_id JOIN sections s ON s.id=i.section_id
        WHERE ri.reservation_id=:id ORDER BY i.label
    """, id=order["reservation_id"])
    order["event"] = one(connection, "SELECT id,title,starts_at,status FROM events WHERE id=:id", id=order["event_id"])
    order["reservation"] = one(connection, "SELECT status,expires_at FROM reservations WHERE id=:id", id=order["reservation_id"])
    order["payment"] = one(connection, "SELECT id,status,method,amount,currency,reference FROM payments WHERE order_id=:id", id=order["id"])
    order["tickets"] = many(connection, "SELECT id,code,status,entry_id FROM tickets WHERE order_id=:id ORDER BY id", id=order["id"])
    return order


def find_order(connection, order_id, user):
    order = one(connection, "SELECT * FROM orders WHERE id=:id", id=order_id)
    if not order:
        raise HTTPException(404, "Orden no encontrada.")
    owns(user, order["user_id"])
    return order


@router.post("/orders", status_code=201)
def create_order(data: OrderInput, user=Depends(current_user)):
    with transaction() as connection:
        expire(connection)
        reservation = one(connection, "SELECT * FROM reservations WHERE id=:id", id=data.reservation_id)
        if not reservation:
            raise HTTPException(404, "Reserva no encontrada.")
        owns(user, reservation["user_id"])
        previous = one(connection, "SELECT * FROM orders WHERE reservation_id=:id", id=data.reservation_id)
        if previous:
            return order_view(connection, previous)
        if reservation["status"] != "ACTIVA":
            raise HTTPException(409, "La reserva ya no está activa.")
        total = one(connection, "SELECT SUM(price) AS total FROM reservation_items WHERE reservation_id=:id", id=reservation["id"])["total"]
        order_id = uid()
        execute(connection, """
            INSERT INTO orders VALUES (:id,:user,:reservation,:event,:total,'COP','PENDIENTE_PAGO',:date,:correlation)
        """, id=order_id, user=reservation["user_id"], reservation=reservation["id"], event=reservation["event_id"],
            total=total, date=now(), correlation=reservation["correlation_id"])
        emit(connection, "ordenes", "OrdenCreada", order_id, reservation["correlation_id"],
             user_id=reservation["user_id"], total=total, currency="COP")
        return order_view(connection, one(connection, "SELECT * FROM orders WHERE id=:id", id=order_id))


@router.get("/orders")
def orders(user=Depends(current_user)):
    with transaction() as connection:
        expire(connection)
        return [order_view(connection, order) for order in many(connection, "SELECT * FROM orders WHERE user_id=:id ORDER BY created_at DESC", id=user["id"])]


@router.get("/orders/{order_id}")
def get_order(order_id: str, user=Depends(current_user)):
    with transaction() as connection:
        expire(connection)
        return order_view(connection, find_order(connection, order_id, user))


@router.post("/orders/{order_id}/pay")
def pay(order_id: str, data: PaymentInput, user=Depends(current_user)):
    if not DEMO_MODE:
        raise HTTPException(503, "La pasarela real aún no está configurada.")
    with transaction() as connection:
        expire(connection)
        order = find_order(connection, order_id, user)
        previous = one(connection, "SELECT * FROM payments WHERE order_id=:id", id=order_id)
        if previous:
            if previous["idempotency_key"] != data.idempotency_key:
                raise HTTPException(409, "Ya existe un pago asociado a esta orden.")
            return order_view(connection, order)
        reservation = one(connection, "SELECT * FROM reservations WHERE id=:id", id=order["reservation_id"])
        event = one(connection, "SELECT * FROM events WHERE id=:id", id=order["event_id"])
        if order["status"] != "PENDIENTE_PAGO" or reservation["status"] != "ACTIVA" or event["status"] not in ("PUBLICADO", "EN_VENTA"):
            raise HTTPException(409, "La orden ya no puede pagarse.")
        entries = many(connection, """
            SELECT i.id FROM reservation_items ri JOIN inventory i ON i.id=ri.entry_id
            WHERE ri.reservation_id=:id AND i.reservation_id=:id AND i.status='RESERVADA' AND i.expires_at>:date
        """, id=reservation["id"], date=now())
        count = one(connection, "SELECT COUNT(*) AS n FROM reservation_items WHERE reservation_id=:id", id=reservation["id"])["n"]
        if not entries or len(entries) != count:
            raise HTTPException(409, "Las entradas ya no están retenidas.")
        payment_id = uid()
        approved = data.outcome == "approved"
        payment_state = "CONFIRMADO" if approved else "RECHAZADO"
        execute(connection, "INSERT INTO payments VALUES (:id,:order,:amount,:currency,:method,:status,:reference,:date,:key)",
                id=payment_id, order=order_id, amount=order["total"], currency=order["currency"], method=data.method,
                status=payment_state, reference=f"DEMO-{uid()}", date=now(), key=data.idempotency_key)
        correlation = order["correlation_id"]
        emit(connection, "pagos", "PagoConfirmado" if approved else "PagoRechazado", payment_id, correlation,
             order_id=order_id, user_id=order["user_id"], amount=order["total"], currency=order["currency"])
        if not approved:
            release(connection, reservation, "FALLIDA")
            execute(connection, "UPDATE orders SET status='FALLIDA' WHERE id=:id", id=order_id)
            return order_view(connection, one(connection, "SELECT * FROM orders WHERE id=:id", id=order_id))
        execute(connection, "UPDATE inventory SET status='VENDIDA',order_id=:order,expires_at=NULL WHERE reservation_id=:reservation AND status='RESERVADA'",
                order=order_id, reservation=reservation["id"])
        execute(connection, "UPDATE reservations SET status='CONFIRMADA' WHERE id=:id", id=reservation["id"])
        execute(connection, "UPDATE orders SET status='CONFIRMADA' WHERE id=:id", id=order_id)
        emit(connection, "inventario", "EntradasVendidas", order["event_id"], correlation,
             order_id=order_id, entry_ids=[entry["id"] for entry in entries])
        emit(connection, "reservas", "ReservaConfirmada", reservation["id"], correlation, order_id=order_id)
        emit(connection, "ordenes", "CompraConfirmada", order_id, correlation, user_id=order["user_id"], total=order["total"])
        for entry in entries:
            execute(connection, """
                INSERT INTO tickets (id,order_id,entry_id,event_id,code,status,issued_at)
                VALUES (:id,:order,:entry,:event,:code,'EMITIDA',:date)
            """, id=uid(), order=order_id, entry=entry["id"], event=order["event_id"],
                code=secrets.token_urlsafe(24), date=now())
        emit(connection, "boletas", "BoletasEmitidas", order_id, correlation, user_id=order["user_id"], quantity=count)
        return order_view(connection, one(connection, "SELECT * FROM orders WHERE id=:id", id=order_id))


@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str, user=Depends(current_user)):
    with transaction() as connection:
        expire(connection)
        order = find_order(connection, order_id, user)
        if order["status"] == "CONFIRMADA":
            raise HTTPException(409, "Una orden confirmada necesita un proceso de devolución.")
        if order["status"] == "PENDIENTE_PAGO":
            reservation = one(connection, "SELECT * FROM reservations WHERE id=:id", id=order["reservation_id"])
            release(connection, reservation, "CANCELADA")
            emit(connection, "ordenes", "OrdenCancelada", order_id, order["correlation_id"])
        return order_view(connection, one(connection, "SELECT * FROM orders WHERE id=:id", id=order_id))


@router.get("/tickets")
def tickets(user=Depends(current_user)):
    with read() as connection:
        return many(connection, """
            SELECT t.*,e.title,e.starts_at,v.name AS venue,c.name AS city,i.label,s.name AS section
            FROM tickets t JOIN orders o ON o.id=t.order_id JOIN events e ON e.id=t.event_id
            JOIN inventory i ON i.id=t.entry_id JOIN sections s ON s.id=i.section_id
            JOIN venues v ON v.id=e.venue_id JOIN cities c ON c.id=e.city_id
            WHERE o.user_id=:id ORDER BY t.issued_at DESC
        """, id=user["id"])


@router.get("/tickets/{ticket_id}/qr")
def ticket_qr(ticket_id: str, user=Depends(current_user)):
    with read() as connection:
        ticket = one(connection, "SELECT t.*,o.user_id FROM tickets t JOIN orders o ON o.id=t.order_id WHERE t.id=:id", id=ticket_id)
        if not ticket:
            raise HTTPException(404, "Boleta no encontrada.")
        owns(user, ticket["user_id"])
        image = qrcode.make(ticket["code"])
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        buffer.seek(0)
        return StreamingResponse(buffer, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/validate")
def validate(data: ValidationInput, user=Depends(require("VALIDADOR", "ADMIN"))):
    with transaction() as connection:
        ticket = one(connection, """
            SELECT t.*,e.status AS event_status,e.starts_at,e.ends_at,o.correlation_id
            FROM tickets t JOIN events e ON e.id=t.event_id JOIN orders o ON o.id=t.order_id WHERE t.code=:code
        """, code=data.code.strip())
        result = "CODIGO_INVALIDO"
        if ticket:
            if ticket["event_id"] != data.event_id:
                result = "EVENTO_INCORRECTO"
            elif ticket["status"] != "EMITIDA":
                result = "YA_VALIDADA" if ticket["status"] == "VALIDADA" else "ANULADA"
            elif ticket["event_status"] == "CANCELADO" or ticket["ends_at"] <= now():
                result = "EVENTO_CERRADO"
            elif not DEMO_MODE and ticket["starts_at"] - 7200 > now():
                result = "FUERA_DE_HORARIO"
            else:
                updated = execute(connection, "UPDATE tickets SET status='VALIDADA',validated_at=:date WHERE id=:id AND status='EMITIDA'",
                                  date=now(), id=ticket["id"])
                result = "ACCESO_PERMITIDO" if updated.rowcount == 1 else "YA_VALIDADA"
        validation_id = uid()
        execute(connection, "INSERT INTO validations VALUES (:id,:ticket,:validator,:event,:result,:device,:date)",
                id=validation_id, ticket=ticket["id"] if ticket else None, validator=user["id"], event=data.event_id,
                result=result, device=data.device, date=now())
        emit(connection, "boletas", "BoletaValidada" if result == "ACCESO_PERMITIDO" else "ValidacionRechazada",
             ticket["id"] if ticket else validation_id, ticket["correlation_id"] if ticket else None, result=result, event_id=data.event_id)
        return {"result": result, "allowed": result == "ACCESO_PERMITIDO", "ticket_id": ticket["id"] if ticket else None}


@router.get("/validation/events")
def validation_events(_user=Depends(require("VALIDADOR", "ADMIN"))):
    with read() as connection:
        return many(connection, """
            SELECT e.id,e.title,e.starts_at,e.ends_at,c.name AS city FROM events e
            JOIN cities c ON c.id=e.city_id WHERE e.status IN ('PUBLICADO','EN_VENTA','AGOTADO')
            AND e.ends_at>:date ORDER BY e.starts_at
        """, date=now())


@router.post("/orders/{order_id}/refund")
def refund(order_id: str, user=Depends(require("ADMIN"))):
    if not DEMO_MODE:
        raise HTTPException(503, "La pasarela real aún no está configurada.")
    with transaction() as connection:
        order = find_order(connection, order_id, user)
        payment = one(connection, "SELECT * FROM payments WHERE order_id=:id", id=order_id)
        if not payment or payment["status"] not in ("CONFIRMADO", "REEMBOLSADO"):
            raise HTTPException(409, "No existe un pago confirmado.")
        event = one(connection, "SELECT status FROM events WHERE id=:id", id=order["event_id"])
        if event["status"] != "CANCELADO":
            raise HTTPException(409, "La devolución de demostración requiere un evento cancelado.")
        if payment["status"] == "CONFIRMADO":
            execute(connection, "UPDATE payments SET status='REEMBOLSADO' WHERE id=:id", id=payment["id"])
            emit(connection, "pagos", "PagoReembolsado", payment["id"], order["correlation_id"], order_id=order_id, amount=payment["amount"])
        return order_view(connection, order)
