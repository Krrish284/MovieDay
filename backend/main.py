"""TicketFlow API. Run:  uvicorn backend.main:app --reload"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from .config import ROOT, settings
from .database import SessionLocal, engine
from .models import Base, Show
from .realtime import hub
from .routers import admin, auth, bookings, catalog, staff
from .services.errors import AppError
from .workers import workers

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("ticketflow")

FRONTEND = ROOT / "frontend"


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    if settings.SEED_ON_START:
        from .seed import seed

        result = seed()
        if result.get("seeded"):
            log.info("Seeded demo data: %s", result)
    await hub.start()
    if settings.ENABLE_WORKERS:
        workers.start()
    from .locks import get_lock_store

    log.info("Seat lock backend: %s", get_lock_store().name)
    try:
        yield
    finally:
        workers.shutdown()
        await hub.stop()


app = FastAPI(title="TicketFlow", version="1.0.0", lifespan=lifespan)

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data: blob: https://image.tmdb.org; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self' ws: wss:; frame-ancestors 'none'"
    ),
}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for key, value in SECURITY_HEADERS.items():
        response.headers.setdefault(key, value)
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError):
    return JSONResponse(status_code=exc.status, content=exc.to_dict())


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    first = exc.errors()[0] if exc.errors() else {}
    field = ".".join(str(p) for p in first.get("loc", []) if p != "body")
    return JSONResponse(status_code=422, content={"code": "VALIDATION", "detail": f"{field}: {first.get('msg', 'invalid input')}".strip(": ")})


for module in (auth, catalog, bookings, staff, admin):
    app.include_router(module.router)


@app.get("/api/health")
def health():
    with SessionLocal() as s:
        s.execute(select(1))
    return {"status": "ok"}


@app.websocket("/ws/shows/{show_id}")
async def show_feed(ws: WebSocket, show_id: int):
    """Live seat updates for everyone looking at one show."""
    await hub.connect(show_id, ws)
    try:
        await ws.send_json({"type": "hello", "show_id": show_id})
        while True:
            message = await ws.receive_text()
            if message == "ping":
                await ws.send_text("pong")
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001
        pass
    finally:
        hub.disconnect(show_id, ws)


if FRONTEND.exists():
    app.mount("/css", StaticFiles(directory=FRONTEND / "css"), name="css")
    app.mount("/js", StaticFiles(directory=FRONTEND / "js"), name="js")
    app.mount("/vendor", StaticFiles(directory=FRONTEND / "vendor"), name="vendor")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith(("api/", "ws/")):
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        return FileResponse(FRONTEND / "index.html")
