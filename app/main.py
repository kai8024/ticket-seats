import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import auth, catalog, commerce, reporting, reservations
from .config import DEMO_MODE
from .db import initialize, one, read, transaction
from .messaging import publish_pending

logger = logging.getLogger(__name__)
STATIC = Path(__file__).parent.parent / "web"
SERVICE_DOMAIN = os.getenv("SERVICE_DOMAIN", "all")
RUN_MAINTENANCE = os.getenv("RUN_MAINTENANCE", "true").lower() == "true"


def maintenance():
    with transaction() as connection:
        reservations.expire(connection)
        catalog.advance_statuses(connection)
    publish_pending()


async def background():
    while True:
        try:
            await asyncio.to_thread(maintenance)
        except Exception:
            logger.exception("Error en mantenimiento periódico")
        await asyncio.sleep(5)


@asynccontextmanager
async def lifespan(_app):
    initialize()
    with transaction() as connection:
        auth.bootstrap_users(connection)
        catalog.bootstrap_catalog(connection)
    task = None
    if RUN_MAINTENANCE:
        maintenance()
        task = asyncio.create_task(background())
    try:
        yield
    finally:
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="Ticket Seats", version="1.0.0", description="API de boletería y control de acceso", lifespan=lifespan)
domains = {
    "users": (auth.router, auth.admin_router, reservations.router),
    "catalog": (catalog.router,),
    "commerce": (commerce.router,),
    "messaging": (reporting.messaging_router,),
    "notifications": (reporting.notifications_router,),
    "audit": (reporting.audit_router,),
}
for domain, routers in domains.items():
    if SERVICE_DOMAIN in ("all", domain):
        for router in routers:
            app.include_router(router)


@app.get("/healthz", include_in_schema=False)
def health():
    with read() as connection:
        one(connection, "SELECT 1 AS ok")
    return {"status": "ok"}


@app.get("/api/config")
def configuration():
    return {"demo_mode": DEMO_MODE, "currency": "COP"}


if STATIC.exists():
    app.mount("/assets", StaticFiles(directory=STATIC), name="assets")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")
