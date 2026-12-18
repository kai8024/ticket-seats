import os
import base64
import io
import secrets
import tempfile
import subprocess
import sys
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

test_directory = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = "sqlite:///" + Path(test_directory.name, "test.db").as_posix()
os.environ["ADMIN_PASSWORD"] = secrets.token_urlsafe(32)
os.environ["DEMO_MODE"] = "true"
os.environ["JWT_SECRET"] = secrets.token_urlsafe(48)
os.environ["KAFKA_BOOTSTRAP_SERVERS"] = ""
os.environ.pop("SMTP_HOST", None)

from app.main import app
from app.db import engine, execute, transaction, now
from app.messaging import publish_pending


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as http:
        yield http
    engine.dispose()


def register(client, name):
    email = f"{name}-{secrets.token_hex(4)}@example.com"
    password = secrets.token_urlsafe(20)
    result = client.post("/api/auth/register", json={
        "document_number": secrets.token_hex(8), "first_name": name, "last_name": "Test",
        "email": email, "phone": "3001234567", "password": password,
    })
    assert result.status_code == 201, result.text
    assert client.post("/api/auth/verify", json={"token": result.json()["demo_token"]}).status_code == 200
    result = client.post("/api/auth/login", json={"email": email, "password": password})
    assert result.status_code == 200, result.text
    return {"Authorization": f"Bearer {result.json()['access_token']}"}, result.json()["user"]["id"]


def admin(client):
    login = client.post("/api/auth/login", json={"email": "admin@ticketseats.local", "password": os.environ["ADMIN_PASSWORD"]})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def selection(client):
    event = client.get("/api/events").json()[0]
    detail = client.get(f"/api/events/{event['id']}").json()
    entries = [e["id"] for s in detail["sections"] for e in s["entries"] if e["status"] == "DISPONIBLE"]
    return event["id"], entries


def reserve(client, headers, event, entries, key=None):
    return client.post("/api/reservations", headers=headers, json={
        "event_id": event, "entry_ids": entries, "idempotency_key": key or secrets.token_hex(16),
    })


def test_checkout_and_single_admission(client):
    buyer, _ = register(client, "buyer")
    event_id, entries = selection(client)
    key = secrets.token_hex(12)
    response = reserve(client, buyer, event_id, entries[:2], key)
    assert response.status_code == 201, response.text
    reservation = response.json()
    assert reserve(client, buyer, event_id, entries[:2], key).json()["id"] == reservation["id"]
    order = client.post("/api/orders", headers=buyer, json={"reservation_id": reservation["id"]}).json()
    payment = {"method": "PSE", "idempotency_key": secrets.token_hex(10), "outcome": "approved"}
    response = client.post(f"/api/orders/{order['id']}/pay", headers=buyer, json=payment)
    assert response.status_code == 200, response.text
    confirmed = response.json()
    assert confirmed["status"] == "CONFIRMADA"
    assert len(confirmed["tickets"]) == 2
    assert client.post(f"/api/orders/{order['id']}/pay", headers=buyer, json=payment).json()["tickets"] == confirmed["tickets"]
    ticket = confirmed["tickets"][0]
    assert client.get(f"/api/tickets/{ticket['id']}/qr", headers=buyer).headers["content-type"] == "image/png"
    assert client.post("/api/validate", headers=buyer, json={"code": ticket["code"], "event_id": event_id}).status_code == 403
    administrator = admin(client)
    with transaction() as connection:
        execute(connection, "UPDATE events SET starts_at=:start WHERE id=:id", start=now()-60, id=event_id)
    assert any(event["id"] == event_id for event in client.get("/api/validation/events", headers=administrator).json())
    data = {"code": ticket["code"], "event_id": event_id}
    assert client.post("/api/validate", headers=administrator, json=data).json()["allowed"]
    assert client.post("/api/validate", headers=administrator, json=data).json()["result"] == "YA_VALIDADA"
    publish_pending()
    assert len(client.get("/api/notifications", headers=buyer).json()) >= 2
    assert client.get("/api/audit", headers=administrator, params={"correlation_id": order["correlation_id"]}).json()


def test_concurrent_reservation_and_expiry(client):
    buyer, _ = register(client, "a")
    other, _ = register(client, "b")
    event, entries = selection(client)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda headers: reserve(client, headers, event, entries[:1]), (buyer, other)))
    assert sorted(response.status_code for response in responses) == [201, 409]
    winner = next(response.json() for response in responses if response.status_code == 201)
    with transaction() as connection:
        execute(connection, "UPDATE reservations SET expires_at=:expiry WHERE id=:id", expiry=now()-1, id=winner["id"])
    assert reserve(client, other, event, entries[:1]).status_code == 201


def test_declined_payment_releases_inventory(client):
    buyer, _ = register(client, "decline")
    event, entries = selection(client)
    reservation = reserve(client, buyer, event, entries[:1]).json()
    order = client.post("/api/orders", headers=buyer, json={"reservation_id": reservation["id"]}).json()
    result = client.post(f"/api/orders/{order['id']}/pay", headers=buyer, json={
        "method": "NEQUI", "idempotency_key": secrets.token_hex(10), "outcome": "declined",
    }).json()
    assert result["status"] == "FALLIDA"
    assert result["tickets"] == []
    assert reserve(client, buyer, event, entries[:1]).status_code == 201


def test_all_roles_and_admin_user_creation(client):
    administrator = admin(client)
    profiles = {}
    for role in ("COMPRADOR", "ORGANIZADOR", "VALIDADOR", "ADMIN"):
        email = f"{role.lower()}-{secrets.token_hex(4)}@example.com"
        password = secrets.token_urlsafe(20)
        response = client.post("/api/admin/users", headers=administrator, json={
            "document_number": secrets.token_hex(8), "first_name": role, "last_name": "Prueba",
            "email": email, "phone": "3001234567", "password": password, "roles": [role],
        })
        assert response.status_code == 201, response.text
        login = client.post("/api/auth/login", json={"email": email, "password": password})
        assert login.status_code == 200, login.text
        assert login.json()["user"]["roles"] == [role]
        profiles[role] = {"Authorization": f"Bearer {login.json()['access_token']}"}

    admin_headers = profiles["ADMIN"]
    buyer = profiles["COMPRADOR"]
    organizer = profiles["ORGANIZADOR"]
    validator = profiles["VALIDADOR"]
    assert client.get("/api/admin/users", headers=admin_headers).status_code == 200
    assert client.get("/api/admin/users", headers=organizer).status_code == 403
    assert client.get("/api/manage/events", headers=buyer).status_code == 403
    assert client.get("/api/validation/events", headers=buyer).status_code == 403
    assert client.get("/api/reports", headers=validator).status_code == 403
    city = client.post("/api/cities", headers=admin_headers, json={
        "name": "Ciudad " + secrets.token_hex(4), "department": "Prueba", "shard": "shard-prueba",
    }).json()
    venue = client.post("/api/venues", headers=admin_headers, json={
        "city_id": city["id"], "name": "Escenario de prueba", "address": "Calle 1", "capacity": 20,
    }).json()
    iso = lambda ts: datetime.fromtimestamp(ts, timezone.utc).isoformat()
    image_buffer = io.BytesIO()
    Image.new("RGB", (180, 100), "#7550f4").save(image_buffer, format="PNG")
    image_data = "data:image/png;base64," + base64.b64encode(image_buffer.getvalue()).decode()
    response = client.post("/api/manage/events", headers=organizer, json={
        "city_id": city["id"], "venue_id": venue["id"], "title": "Evento de prueba por rol",
        "description": "Evento exclusivo para pruebas automatizadas", "category": "Música",
        "starts_at": iso(now()+3600), "ends_at": iso(now()+7200), "image": "music",
        "image_data": image_data,
        "sections": [{"name": "General", "kind": "GENERAL", "capacity": 8, "price": 20000,
                      "sale_start": iso(now()-60), "sale_end": iso(now()+3600)}],
    })
    assert response.status_code == 201, response.text
    event_id = response.json()["id"]
    version = response.json()["image_version"]
    assert version
    assert client.get(f"/api/events/{event_id}/image").status_code == 404
    assert client.get(f"/api/manage/events/{event_id}/image", headers=organizer).headers["content-type"] == "image/jpeg"
    assert client.get(f"/api/manage/events/{event_id}/image", headers=buyer).status_code == 403
    assert client.post(f"/api/manage/events/{event_id}/publish", headers=organizer).status_code == 200
    detail = client.get(f"/api/events/{event_id}").json()
    assert detail["image_version"] == version
    assert any(item["id"] == event_id and item["image_version"] == version for item in client.get("/api/events").json())
    photo = client.get(f"/api/events/{event_id}/image")
    assert photo.status_code == 200
    assert photo.headers["content-type"] == "image/jpeg"
    with Image.open(io.BytesIO(photo.content)) as image:
        assert image.size == (180, 100)
    assert client.get(f"/api/events/{event_id}/image", headers={"If-None-Match": photo.headers["etag"]}).status_code == 304
    assert client.put(f"/api/manage/events/{event_id}/image", headers=buyer, json={"image_data": image_data}).status_code == 403
    assert client.put(f"/api/manage/events/{event_id}/image", headers=organizer, json={"image_data": "data:image/png;base64,bm90IGFuIGltYWdl"}).status_code == 422
    image_buffer = io.BytesIO()
    Image.new("RGB", (240, 120), "#d9ff63").save(image_buffer, format="JPEG")
    replacement = "data:image/jpeg;base64," + base64.b64encode(image_buffer.getvalue()).decode()
    updated = client.put(f"/api/manage/events/{event_id}/image", headers=organizer, json={"image_data": replacement})
    assert updated.status_code == 200 and updated.json()["image_version"] != version
    assert client.get(f"/api/events/{event_id}/image").headers["etag"] != photo.headers["etag"]
    entry = detail["sections"][0]["entries"][0]["id"]
    assert client.put(f"/api/manage/events/{event_id}/inventory/{entry}", headers=organizer, json={"blocked": True}).json()["status"] == "BLOQUEADA"
    assert client.put(f"/api/manage/events/{event_id}/inventory/{entry}", headers=organizer, json={"blocked": False}).json()["status"] == "DISPONIBLE"
    assert client.get("/api/reports", headers=organizer).status_code == 200
    assert client.get("/api/validation/events", headers=validator).status_code == 200
    reservation = reserve(client, buyer, event_id, [entry]).json()
    order = client.post("/api/orders", headers=buyer, json={"reservation_id": reservation["id"]}).json()
    confirmed = client.post(f"/api/orders/{order['id']}/pay", headers=buyer, json={
        "method": "PSE", "idempotency_key": secrets.token_hex(10), "outcome": "approved",
    }).json()
    ticket = confirmed["tickets"][0]
    assert client.post("/api/validate", headers=validator, json={"code": ticket["code"], "event_id": event_id}).json()["allowed"]
    assert client.get("/api/admin/access", headers=admin_headers).status_code == 200


def test_local_setup_overrides_cloud_environment():
    script = """
import os, secrets, sys
from unittest.mock import patch
from pathlib import Path
os.environ["DATABASE_URL"] = "postgresql://invalid:invalid@invalid.invalid/remote"
os.environ["KAFKA_BOOTSTRAP_SERVERS"] = "invalid.invalid:9092"
from app.local_setup import main
sys.argv = ["local_setup", "--data-dir", sys.argv[1], "init"]
with patch("builtins.input", side_effect=["local@example.com", "Local", "Admin", "CC", "123456", "3001234567"]), patch("getpass.getpass", return_value=secrets.token_urlsafe(24)):
    main()
"""
    import sqlite3
    with tempfile.TemporaryDirectory() as directory:
        completed = subprocess.run([sys.executable, "-c", script, directory], capture_output=True, text=True, timeout=30)
        assert completed.returncode == 0, completed.stderr
        connection = sqlite3.connect(Path(directory) / "ticket-seats.db")
        try:
            roles = connection.execute("""
                SELECT role FROM user_roles JOIN users ON users.id=user_roles.user_id WHERE email='local@example.com'
            """).fetchall()
            assert roles == [("ADMIN",)]
        finally:
            connection.close()
