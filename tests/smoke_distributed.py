"""Run inside the users container against the Docker gateway."""
import json
import os
import secrets
import time
import urllib.request


def request(path, data=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    body = json.dumps(data).encode() if data is not None else None
    with urllib.request.urlopen(urllib.request.Request("http://gateway/api" + path, body, headers), timeout=20) as response:
        if response.headers.get_content_type() == "image/png":
            return response.read()
        return json.load(response)


for service in ("users", "catalog", "commerce", "messaging", "notifications", "audit"):
    for attempt in range(30):
        try:
            with urllib.request.urlopen(f"http://{service}:8000/healthz", timeout=2):
                break
        except OSError:
            time.sleep(1)
    else:
        raise AssertionError(f"Service {service} did not become ready.")


identifier = secrets.token_hex(8)
email = f"smoke-{identifier}@example.com"
password = secrets.token_urlsafe(24)
registered = request("/auth/register", {
    "document_number": identifier, "first_name": "Smoke", "last_name": "Test",
    "email": email, "phone": "3001234567", "password": password,
})
request("/auth/verify", {"token": registered["demo_token"]})
buyer = request("/auth/login", {"email": email, "password": password})["access_token"]
event = request("/events")[0]
detail = request("/events/" + event["id"])
entry = next(entry for section in detail["sections"] for entry in section["entries"] if entry["status"] == "DISPONIBLE")
reservation = request("/reservations", {
    "event_id": event["id"], "entry_ids": [entry["id"]], "idempotency_key": secrets.token_hex(12),
}, buyer)
order = request("/orders", {"reservation_id": reservation["id"]}, buyer)
payment = request("/orders/" + order["id"] + "/pay", {
    "method": "PSE", "idempotency_key": secrets.token_hex(12), "outcome": "approved",
}, buyer)
assert payment["status"] == "CONFIRMADA"
ticket = payment["tickets"][0]
assert request("/tickets/" + ticket["id"] + "/qr", token=buyer).startswith(b"\x89PNG")
admin = request("/auth/login", {"email": os.getenv("ADMIN_EMAIL", "admin@ticketseats.local"),
                                "password": os.environ["ADMIN_PASSWORD"]})["access_token"]
assert any(item["id"] == event["id"] for item in request("/validation/events", token=admin))
validation = {"code": ticket["code"], "event_id": event["id"]}
assert request("/validate", validation, admin)["allowed"]
assert request("/validate", validation, admin)["result"] == "YA_VALIDADA"
for attempt in range(60):
    notices = request("/notifications", token=buyer)
    audit = request("/audit?correlation_id=" + order["correlation_id"], token=admin)
    if len(notices) >= 2 and any(event["event_type"] == "BoletasEmitidas" for event in audit):
        break
    time.sleep(1)
else:
    raise AssertionError("Kafka projections were not received.")
report = request("/reports", token=admin)
assert any(state["status"] == "CONFIRMADA" for state in report["orders"])
print("Compra, QR, acceso único, Kafka, notificaciones y reportes verificados.")
