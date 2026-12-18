from datetime import datetime, timezone
from typing import Literal
import base64
import binascii
import hashlib
import io

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from PIL import Image, ImageOps
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from .auth import owns, require
from .config import DEMO_MODE
from .db import execute, many, now, one, read, transaction, uid
from .messaging import emit
from .reservations import expire, release

router = APIRouter(prefix="/api", tags=["Eventos e inventario"])
manager = require("ORGANIZADOR", "ADMIN")
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_DATA_LENGTH = ((MAX_IMAGE_BYTES + 2) // 3) * 4 + 100
IMAGE_TYPES = ("data:image/jpeg;base64", "data:image/png;base64", "data:image/webp;base64")


class CityInput(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    department: str = Field(min_length=2, max_length=80)
    shard: str = Field(min_length=2, max_length=40)


class VenueInput(BaseModel):
    city_id: str
    name: str = Field(min_length=2, max_length=100)
    address: str = Field(min_length=2, max_length=200)
    capacity: int = Field(gt=0, le=50000)


class SectionInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["NUMERADA", "GENERAL"]
    capacity: int = Field(gt=0, le=10000)
    rows_count: int = Field(default=0, ge=0, le=100)
    seats_per_row: int = Field(default=0, ge=0, le=100)
    price: int = Field(ge=0, le=100000000)
    max_per_order: int = Field(default=6, ge=1, le=10)
    sale_start: datetime
    sale_end: datetime


class EventInput(BaseModel):
    venue_id: str
    city_id: str
    title: str = Field(min_length=3, max_length=120)
    description: str = Field(min_length=5, max_length=4000)
    category: Literal["Música", "Festivales", "Teatro", "Deportes", "Comedia", "Cultura"]
    starts_at: datetime
    ends_at: datetime
    image: Literal["music", "festival", "theatre", "sports", "comedy", "culture"] = "music"
    image_data: str | None = Field(default=None, max_length=MAX_IMAGE_DATA_LENGTH)
    sections: list[SectionInput] = Field(min_length=1, max_length=15)


class EventImageInput(BaseModel):
    image_data: str = Field(max_length=MAX_IMAGE_DATA_LENGTH)


class ScheduleInput(BaseModel):
    starts_at: datetime
    ends_at: datetime


class BlockInput(BaseModel):
    blocked: bool


def epoch(value):
    if value.tzinfo is None:
        raise HTTPException(422, "Incluye zona horaria en la fecha.")
    return int(value.timestamp())


def prepare_event_image(data: str) -> bytes:
    """Validate actual image bytes and store a bounded, optimized JPEG."""
    header, separator, encoded = data.partition(",")
    if not separator or header.lower() not in IMAGE_TYPES:
        raise HTTPException(422, "Selecciona una imagen JPG, PNG o WebP.")
    try:
        raw = base64.b64decode(encoded, validate=True)
        if not raw or len(raw) > MAX_IMAGE_BYTES:
            raise HTTPException(422, "La imagen debe pesar máximo 5 MB.")
        with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as original:
            if original.width * original.height > 24_000_000:
                raise HTTPException(422, "La resolución de la imagen es demasiado alta.")
            image = ImageOps.exif_transpose(original)
            image.thumbnail((1600, 1200))
            if "A" in image.getbands() or "transparency" in image.info:
                transparent = image.convert("RGBA")
                background = Image.new("RGB", transparent.size, "white")
                background.paste(transparent, mask=transparent.getchannel("A"))
                image = background
            else:
                image = image.convert("RGB")
            output = io.BytesIO()
            image.save(output, format="JPEG", quality=82, optimize=True)
            return output.getvalue()
    except (binascii.Error, OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(422, "No se pudo procesar la imagen. Usa un archivo JPG, PNG o WebP válido.")


def save_event_image(connection, event_id: str, content: bytes):
    version = hashlib.sha256(content).hexdigest()
    execute(connection, """
        INSERT INTO event_images (event_id,content,version,updated_at)
        VALUES (:id,:content,:version,:date)
        ON CONFLICT(event_id) DO UPDATE SET content=:content,version=:version,updated_at=:date
    """, id=event_id, content=content, version=version, date=now())


def image_response(image, request: Request, public: bool):
    if not image:
        raise HTTPException(404, "El evento no tiene una imagen personalizada.")
    etag = f'"{image["version"]}"'
    headers = {
        "ETag": etag,
        "Cache-Control": "public, max-age=3600" if public else "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if public and request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(content=bytes(image["content"]), media_type="image/jpeg", headers=headers)


def event_view(connection, event_id):
    identity = one(connection, "SELECT city_id FROM event_identity WHERE id=:id", id=event_id)
    if not identity:
        raise HTTPException(404, "Evento no encontrado.")
    event = one(connection, """
        SELECT e.*,c.name AS city,c.shard,v.name AS venue,v.address,
        (SELECT version FROM event_images WHERE event_id=e.id) AS image_version FROM events e
        JOIN cities c ON c.id=e.city_id JOIN venues v ON v.id=e.venue_id WHERE e.id=:id AND e.city_id=:city
    """, id=event_id, city=identity["city_id"])
    if not event:
        raise HTTPException(404, "Evento no encontrado.")
    event["sections"] = many(connection, "SELECT * FROM sections WHERE event_id=:id ORDER BY price,id", id=event_id)
    for section in event["sections"]:
        section["entries"] = many(connection, """
            SELECT id,label,status FROM inventory WHERE event_id=:event AND city_id=:city AND section_id=:section ORDER BY label
        """, event=event_id, city=event["city_id"], section=section["id"])
        section["counts"] = {state: 0 for state in ("DISPONIBLE", "RESERVADA", "VENDIDA", "BLOQUEADA", "ANULADA")}
        for entry in section["entries"]:
            section["counts"][entry["status"]] += 1
    return event


def editable(connection, event_id, user):
    event = one(connection, "SELECT * FROM events WHERE id=:id", id=event_id)
    if not event:
        raise HTTPException(404, "Evento no encontrado.")
    owns(user, event["owner_id"])
    return event


def create(connection, data, owner_id, image_content=None):
    venue = one(connection, "SELECT * FROM venues WHERE id=:id AND city_id=:city", id=data.venue_id, city=data.city_id)
    if not venue:
        raise HTTPException(422, "El escenario no pertenece a la ciudad seleccionada.")
    start, end = epoch(data.starts_at), epoch(data.ends_at)
    if not now() < start < end:
        raise HTTPException(422, "Las fechas del evento no son válidas.")
    if sum(section.capacity for section in data.sections) > venue["capacity"]:
        raise HTTPException(422, "La capacidad supera el aforo del escenario.")
    if len({section.name.strip().lower() for section in data.sections}) != len(data.sections):
        raise HTTPException(422, "Los nombres de localidades deben ser únicos.")
    event_id = uid()
    execute(connection, "INSERT INTO event_identity VALUES (:id,:city)", id=event_id, city=data.city_id)
    execute(connection, """
        INSERT INTO events VALUES (:id,:owner,:city,:venue,:title,:description,:category,:start,:end,'BORRADOR',:image,:created)
    """, id=event_id, owner=owner_id, city=data.city_id, venue=data.venue_id, title=data.title.strip(),
        description=data.description, category=data.category, start=start, end=end, image=data.image, created=now())
    if image_content is not None:
        save_event_image(connection, event_id, image_content)
    for section in data.sections:
        if section.kind == "NUMERADA" and section.capacity != section.rows_count * section.seats_per_row:
            raise HTTPException(422, "La capacidad numerada debe coincidir con filas por asientos.")
        if section.kind == "GENERAL" and (section.rows_count or section.seats_per_row):
            raise HTTPException(422, "Una localidad general no tiene filas ni asientos.")
        sale_start, sale_end = epoch(section.sale_start), epoch(section.sale_end)
        if not sale_start < sale_end <= start:
            raise HTTPException(422, "La ventana de venta debe terminar antes del inicio.")
        execute(connection, """
            INSERT INTO sections VALUES (:id,:event,:name,:kind,:capacity,:rows,:seats,:price,:maximum,:start,:end)
        """, id=uid(), event=event_id, name=section.name.strip(), kind=section.kind, capacity=section.capacity,
            rows=section.rows_count, seats=section.seats_per_row, price=section.price, maximum=section.max_per_order,
            start=sale_start, end=sale_end)
    emit(connection, "eventos", "EventoCreado", event_id, city_id=data.city_id)
    return event_id


def publish(connection, event):
    if event["status"] in ("PUBLICADO", "EN_VENTA", "AGOTADO"):
        return
    if event["status"] != "BORRADOR" or event["starts_at"] <= now():
        raise HTTPException(409, "No se puede publicar este evento.")
    sections = many(connection, "SELECT * FROM sections WHERE event_id=:id", id=event["id"])
    for section in sections:
        for number in range(section["capacity"]):
            label = f"Cupo {number+1:04d}"
            if section["kind"] == "NUMERADA":
                label = f"F{number//section['seats_per_row']+1:02d} · A{number%section['seats_per_row']+1:02d}"
            entry_id = uid()
            execute(connection, "INSERT INTO inventory_identity VALUES (:id,:city)", id=entry_id, city=event["city_id"])
            execute(connection, """
                INSERT INTO inventory (id,event_id,city_id,section_id,label,status)
                VALUES (:id,:event,:city,:section,:label,'DISPONIBLE')
            """, id=entry_id, event=event["id"], city=event["city_id"], section=section["id"], label=label)
    execute(connection, "UPDATE events SET status='PUBLICADO' WHERE id=:id", id=event["id"])
    emit(connection, "eventos", "EventoPublicado", event["id"], city_id=event["city_id"],
         layout=[{"id": s["id"], "name": s["name"], "capacity": s["capacity"], "kind": s["kind"]} for s in sections])


def advance_statuses(connection):
    for event in many(connection, "SELECT id,status,starts_at,ends_at FROM events WHERE status IN ('PUBLICADO','EN_VENTA','AGOTADO')"):
        state = event["status"]
        if event["ends_at"] <= now():
            state = "FINALIZADO"
        elif event["status"] == "PUBLICADO" and one(connection, """
            SELECT id FROM sections WHERE event_id=:id AND sale_start<=:date AND sale_end>:date LIMIT 1
        """, id=event["id"], date=now()):
            state = "EN_VENTA"
        elif event["status"] == "EN_VENTA" and not one(connection, """
            SELECT id FROM inventory WHERE event_id=:id AND status<>'VENDIDA' LIMIT 1
        """, id=event["id"]):
            state = "AGOTADO"
        if state != event["status"]:
            execute(connection, "UPDATE events SET status=:state WHERE id=:id", state=state, id=event["id"])
            emit(connection, "eventos", "EstadoEvento", event["id"], previous=event["status"], status=state)


@router.get("/cities")
def cities():
    with read() as connection:
        return many(connection, "SELECT * FROM cities ORDER BY name")


@router.post("/cities", status_code=201)
def add_city(data: CityInput, _user=Depends(require("ADMIN"))):
    try:
        with transaction() as connection:
            city_id = uid()
            execute(connection, "INSERT INTO cities VALUES (:id,:name,:department,:shard)", id=city_id, **data.model_dump())
            return {"id": city_id, **data.model_dump()}
    except IntegrityError:
        raise HTTPException(409, "La ciudad ya existe.")


@router.get("/venues")
def venues(city_id: str = ""):
    with read() as connection:
        return many(connection, "SELECT * FROM venues WHERE (:city='' OR city_id=:city) ORDER BY name", city=city_id)


@router.post("/venues", status_code=201)
def add_venue(data: VenueInput, _user=Depends(require("ADMIN"))):
    try:
        with transaction() as connection:
            venue_id = uid()
            execute(connection, "INSERT INTO venues VALUES (:id,:city_id,:name,:address,:capacity)", id=venue_id, **data.model_dump())
            return {"id": venue_id, **data.model_dump()}
    except IntegrityError:
        raise HTTPException(409, "La ciudad no existe o el escenario ya está registrado.")


@router.get("/events")
def events(city_id: str = "", category: str = "", q: str = ""):
    with read() as connection:
        return many(connection, """
            SELECT e.id,e.title,e.description,e.category,e.starts_at,e.image,e.status,c.name AS city,
              (SELECT version FROM event_images WHERE event_id=e.id) AS image_version,
              c.id AS city_id,v.name AS venue,(SELECT MIN(price) FROM sections WHERE event_id=e.id) AS price
            FROM events e JOIN cities c ON c.id=e.city_id JOIN venues v ON v.id=e.venue_id
            WHERE e.status IN ('PUBLICADO','EN_VENTA','AGOTADO') AND e.starts_at>:date
              AND (:city='' OR e.city_id=:city) AND (:category='' OR e.category=:category)
              AND LOWER(e.title || ' ' || e.description || ' ' || c.name) LIKE :query
            ORDER BY e.starts_at
        """, date=now(), city=city_id, category=category, query=f"%{q.lower()}%")


@router.get("/events/{event_id}")
def event_detail(event_id: str):
    with transaction() as connection:
        expire(connection)
        event = event_view(connection, event_id)
        if event["status"] == "BORRADOR":
            raise HTTPException(404, "Evento no encontrado.")
        return event


@router.get("/events/{event_id}/image", response_class=Response)
def public_event_image(event_id: str, request: Request):
    with read() as connection:
        image = one(connection, """
            SELECT i.content,i.version FROM event_images i JOIN events e ON e.id=i.event_id
            WHERE e.id=:id AND e.status<>'BORRADOR'
        """, id=event_id)
        return image_response(image, request, public=True)


@router.get("/manage/events")
def manage_events(user=Depends(manager)):
    with read() as connection:
        return many(connection, """
            SELECT e.*,c.name AS city,v.name AS venue,
            (SELECT COUNT(*) FROM inventory WHERE event_id=e.id AND status='VENDIDA') AS sold,
            (SELECT COALESCE(SUM(capacity),0) FROM sections WHERE event_id=e.id) AS capacity
            FROM events e JOIN cities c ON c.id=e.city_id JOIN venues v ON v.id=e.venue_id
            WHERE (:admin=1 OR owner_id=:user) ORDER BY created_at DESC
        """, admin=int("ADMIN" in user["roles"]), user=user["id"])


@router.post("/manage/events", status_code=201)
def create_event(data: EventInput, user=Depends(manager)):
    image = prepare_event_image(data.image_data) if data.image_data is not None else None
    with transaction() as connection:
        return event_view(connection, create(connection, data, user["id"], image))


@router.get("/manage/events/{event_id}")
def manage_detail(event_id: str, user=Depends(manager)):
    with read() as connection:
        editable(connection, event_id, user)
        return event_view(connection, event_id)


@router.get("/manage/events/{event_id}/image", response_class=Response)
def manage_event_image(event_id: str, request: Request, user=Depends(manager)):
    with read() as connection:
        editable(connection, event_id, user)
        image = one(connection, "SELECT content,version FROM event_images WHERE event_id=:id", id=event_id)
        return image_response(image, request, public=False)


@router.put("/manage/events/{event_id}/image")
def update_event_image(event_id: str, data: EventImageInput, user=Depends(manager)):
    content = prepare_event_image(data.image_data)
    with transaction() as connection:
        event = editable(connection, event_id, user)
        if event["status"] in ("CANCELADO", "FINALIZADO"):
            raise HTTPException(409, "El evento está cerrado.")
        save_event_image(connection, event_id, content)
        emit(connection, "eventos", "ImagenEventoActualizada", event_id)
        return {"image_version": hashlib.sha256(content).hexdigest()}


@router.post("/manage/events/{event_id}/publish")
def publish_event(event_id: str, user=Depends(manager)):
    with transaction() as connection:
        event = editable(connection, event_id, user)
        publish(connection, event)
        return event_view(connection, event_id)


@router.post("/manage/events/{event_id}/cancel")
def cancel_event(event_id: str, user=Depends(manager)):
    with transaction() as connection:
        event = editable(connection, event_id, user)
        if event["status"] == "CANCELADO":
            return event_view(connection, event_id)
        if event["status"] == "FINALIZADO":
            raise HTTPException(409, "El evento ya finalizó.")
        for reservation in many(connection, "SELECT * FROM reservations WHERE event_id=:id AND status='ACTIVA'", id=event_id):
            release(connection, reservation, "CANCELADA")
        recipients = [r["user_id"] for r in many(connection, "SELECT DISTINCT user_id FROM orders WHERE event_id=:id AND status='CONFIRMADA'", id=event_id)]
        execute(connection, "UPDATE events SET status='CANCELADO' WHERE id=:id", id=event_id)
        execute(connection, "UPDATE inventory SET status='ANULADA' WHERE event_id=:id", id=event_id)
        execute(connection, "UPDATE tickets SET status='ANULADA' WHERE event_id=:id", id=event_id)
        emit(connection, "eventos", "EventoCancelado", event_id, recipients=recipients)
        return event_view(connection, event_id)


@router.post("/manage/events/{event_id}/reschedule")
def reschedule(event_id: str, data: ScheduleInput, user=Depends(manager)):
    with transaction() as connection:
        event = editable(connection, event_id, user)
        start, end = epoch(data.starts_at), epoch(data.ends_at)
        if event["status"] in ("CANCELADO", "FINALIZADO") or not now() < start < end:
            raise HTTPException(409, "No se puede reprogramar el evento.")
        if one(connection, "SELECT id FROM sections WHERE event_id=:id AND sale_start>=:start LIMIT 1", id=event_id, start=start):
            raise HTTPException(422, "La nueva fecha debe ser posterior al inicio de todas las ventanas de venta.")
        execute(connection, "UPDATE events SET starts_at=:start,ends_at=:end WHERE id=:id", start=start, end=end, id=event_id)
        execute(connection, "UPDATE sections SET sale_end=:start WHERE event_id=:id AND sale_end>:start", start=start, id=event_id)
        recipients = [r["user_id"] for r in many(connection, "SELECT DISTINCT user_id FROM orders WHERE event_id=:id AND status='CONFIRMADA'", id=event_id)]
        emit(connection, "eventos", "EventoReprogramado", event_id, recipients=recipients, starts_at=start)
        return event_view(connection, event_id)


@router.put("/manage/events/{event_id}/inventory/{entry_id}")
def block_entry(event_id: str, entry_id: str, data: BlockInput, user=Depends(manager)):
    with transaction() as connection:
        event = editable(connection, event_id, user)
        if event["status"] in ("CANCELADO", "FINALIZADO"):
            raise HTTPException(409, "El evento está cerrado.")
        state = "BLOQUEADA" if data.blocked else "DISPONIBLE"
        previous = "DISPONIBLE" if data.blocked else "BLOQUEADA"
        entry = one(connection, "SELECT * FROM inventory WHERE event_id=:event AND id=:id", event=event_id, id=entry_id)
        if not entry or entry["status"] not in (state, previous):
            raise HTTPException(409, "No se puede modificar la entrada.")
        if entry["status"] != state:
            execute(connection, "UPDATE inventory SET status=:state WHERE id=:id", state=state, id=entry_id)
            emit(connection, "inventario", "EntradaBloqueada" if data.blocked else "EntradaDesbloqueada", entry_id, event_id=event_id)
        return {"status": state}


def bootstrap_catalog(connection):
    cities_data = [
        ("bogota", "Bogotá", "Bogotá D.C.", "shard-centro", "Movistar Arena", "Diagonal 61C #26-36"),
        ("medellin", "Medellín", "Antioquia", "shard-antioquia", "Estadio Atanasio Girardot", "Cra. 74 #48-10"),
        ("cali", "Cali", "Valle del Cauca", "shard-valle", "Centro de Eventos Valle del Pacífico", "Autopista Cali-Yumbo"),
        ("barranquilla", "Barranquilla", "Atlántico", "shard-caribe", "Puerta de Oro", "Vía 40 #79B-06"),
    ]
    for city_id, name, department, shard, venue, address in cities_data:
        execute(connection, "INSERT INTO cities VALUES (:id,:name,:department,:shard) ON CONFLICT(id) DO NOTHING",
                id=city_id, name=name, department=department, shard=shard)
        execute(connection, "INSERT INTO venues VALUES (:id,:city,:name,:address,15000) ON CONFLICT(id) DO NOTHING",
                id=f"venue-{city_id}", city=city_id, name=venue, address=address)
    if not DEMO_MODE or one(connection, "SELECT id FROM events LIMIT 1"):
        return
    owner = one(connection, "SELECT id FROM users WHERE email='organizador@demo.ticketseats.co'")
    examples = [
        ("Festival Ciudad Sonora", "Música", "bogota", "music", 14, 85000, "Una noche para conectar con la música en vivo y descubrir nuevos sonidos."),
        ("Vibras al Aire Libre", "Festivales", "medellin", "festival", 22, 120000, "Una experiencia al aire libre con artistas, gastronomía y cultura."),
        ("Teatro bajo las estrellas", "Teatro", "cali", "theatre", 30, 60000, "Historias memorables en una velada de teatro contemporáneo."),
        ("Noche de campeones", "Deportes", "barranquilla", "sports", 38, 75000, "Vive la energía del deporte y comparte una noche inolvidable."),
        ("Risas en escena", "Comedia", "bogota", "comedy", 45, 45000, "Una noche de comedia y grandes momentos compartidos."),
        ("Encuentro de sonidos", "Cultura", "medellin", "culture", 53, 55000, "Arte, música y perspectivas que celebran la creatividad colombiana."),
    ]
    for title, category, city, image, days, price, description in examples:
        start = now() + days * 86400
        date = lambda timestamp: datetime.fromtimestamp(timestamp, timezone.utc)
        data = EventInput(venue_id=f"venue-{city}", city_id=city, title=title, description=description,
                          category=category, starts_at=date(start), ends_at=date(start + 14400), image=image,
                          sections=[
                              SectionInput(name="General", kind="GENERAL", capacity=80, price=price,
                                           sale_start=date(now()-3600), sale_end=date(start-60)),
                              SectionInput(name="Preferencial", kind="NUMERADA", capacity=36, rows_count=4,
                                           seats_per_row=9, price=price+45000, sale_start=date(now()-3600), sale_end=date(start-60)),
                          ])
        event_id = create(connection, data, owner["id"])
        publish(connection, one(connection, "SELECT * FROM events WHERE id=:id", id=event_id))
