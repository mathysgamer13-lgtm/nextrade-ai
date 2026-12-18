"""Point d'entrée du serveur : API, WebSocket, moteur intégré et application web."""
from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.gzip import GZipMiddleware

from . import __version__
from .api import activity, auth, billing, brain, chat, legal, courtier, google, markets, members, portfolio, system
from .config import get_settings
from .db import session_scope
from .engine.loop import engine_loop, hub
from .security import COOKIE, user_from_token

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx journalise chaque URL
log = logging.getLogger("nextrade")

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self' ws: wss:; "
       "manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")


@asynccontextmanager
async def lifespan(app: FastAPI):
    from .data.service import get_market_data
    stop = asyncio.Event()
    tasks = []
    from .bootstrap import ensure_rows
    await asyncio.to_thread(ensure_rows)
    if get_settings().environment != "test":
        await asyncio.to_thread(get_market_data().load_cooldowns)
        tasks.append(asyncio.create_task(hub.run(stop)))
        if get_settings().engine_embedded:
            tasks.append(asyncio.create_task(engine_loop(stop)))
    yield
    stop.set()
    hub.changed.set()
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="NEXTRADE AI", version=__version__, lifespan=lifespan, docs_url=None if get_settings().is_production else "/api/docs", redoc_url=None,
              openapi_url=None if get_settings().is_production else "/api/openapi.json")


def same_origin(origin: str | None, host: str | None) -> bool:
    if not origin:
        return True
    if urlparse(origin).netloc == host:
        return True
    return origin in [o.strip() for o in get_settings().allowed_origins.split(",") if o.strip()]


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api") and request.method not in ("GET", "HEAD", "OPTIONS"):
        if int(request.headers.get("content-length") or 0) > 100_000:
            return JSONResponse({"detail": "Requête trop volumineuse"}, 413)
        # Anti-CSRF : un autre site ne peut ni fixer cet en-tête ni masquer son origine.
        if path not in ("/api/engine/tick", "/api/billing/webhook") and (request.headers.get("x-requested-with") != "nextrade" or not same_origin(request.headers.get("origin"), request.headers.get("host"))):
            return JSONResponse({"detail": "Origine de la requête refusée"}, 403)
    resp = await call_next(request)
    h = resp.headers
    h["X-Content-Type-Options"], h["X-Frame-Options"], h["Referrer-Policy"] = "nosniff", "DENY", "same-origin"
    h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if not path.startswith("/api/docs"):
        h["Content-Security-Policy"] = CSP
    if get_settings().is_production:
        h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if path.startswith("/api"):
        h["Cache-Control"] = "no-store"
    return resp


app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.exception_handler(Exception)
async def unexpected(request: Request, exc: Exception):
    log.exception("Erreur sur %s", request.url.path)
    return JSONResponse({"detail": "Erreur interne. Le détail est dans les journaux du serveur."}, 500)


for r in (auth.router, google.router, members.router, activity.router, chat.router, courtier.router, billing.router, legal.router, markets.router, portfolio.router, brain.router, system.public, system.router):
    app.include_router(r)


@app.websocket("/api/ws")
async def ws(sock: WebSocket):
    def check() -> int | None:
        with session_scope() as s:
            u = user_from_token(s, sock.cookies.get(COOKIE))
            return u.id if u else None
    if not same_origin(sock.headers.get("origin"), sock.headers.get("host")) or (uid := await asyncio.to_thread(check)) is None:
        await sock.close(code=4401)
        return
    await sock.accept()
    hub.add(sock, uid)
    try:
        while True:
            raw = await sock.receive_text()
            if len(raw) > 4000:
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if isinstance(msg, dict) and msg.get("type") == "watch" and isinstance(msg.get("symbols"), list):
                hub.watch(sock, {str(x)[:20] for x in msg["symbols"][:60]})
            elif isinstance(msg, dict) and msg.get("type") == "ping":
                await sock.send_text('{"type":"pong"}')
            elif isinstance(msg, dict) and msg.get("type") == "replay":
                await hub.replay(sock)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        hub.remove(sock)


@app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def spa(path: str):
    root = Path(get_settings().static_dir).resolve()
    if path.startswith("api"):
        return JSONResponse({"detail": "Adresse inconnue"}, 404)
    f = (root / path).resolve()
    if path and f.is_file() and f.is_relative_to(root):
        cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
        media = "application/manifest+json" if path.endswith(".webmanifest") else None
        return FileResponse(f, headers={"Cache-Control": cache}, media_type=media)
    index = root / "index.html"
    if "." in path.rsplit("/", 1)[-1] and not path.startswith("actif/") or not index.is_file():
        return JSONResponse({"detail": "Fichier introuvable"}, 404)
    return FileResponse(index, headers={"Cache-Control": "no-cache"})
