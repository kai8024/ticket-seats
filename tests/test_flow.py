import os
import secrets
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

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
