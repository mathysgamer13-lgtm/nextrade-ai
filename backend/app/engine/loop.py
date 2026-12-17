"""Boucle asynchrone interne au serveur web, et flux WebSocket Binance."""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone

import websockets
from sqlalchemy import select

from ..config import get_settings
from ..data.base import Quote
from ..data.service import get_market_data
from ..db import session_scope, utcnow
from ..events import listeners, recent
from ..models import Asset, Favorite, Position
from ..tenant import EVERYONE, acting
from .cycle import due, run_cycle

log = logging.getLogger("nextrade.loop")


async def engine_loop(stop: asyncio.Event) -> None:
    c = get_settings()
    await asyncio.sleep(2)
    while not stop.is_set():
        started = asyncio.get_running_loop().time()
        try:
            r = await asyncio.to_thread(run_cycle, "schedule")
            log.info("Cycle %s", r["status"])
            if c.learning_embedded:
                await asyncio.to_thread(maybe_learn)
        except Exception:
            log.exception("Cycle en échec, nouvel essai au prochain tour")
        wait = max(5.0, c.engine_interval_seconds - (asyncio.get_running_loop().time() - started))
        try:
            await asyncio.wait_for(stop.wait(), wait)
        except asyncio.TimeoutError:
            pass


def maybe_learn(force: bool = False) -> dict | None:
    from datetime import timedelta

    from ..brain.learning import run_learning
    from ..notify import notify
    from .cycle import done
    if not force and not due("learning", timedelta(days=7)):
        return None
    done("learning", "en cours")
    try:
        r = run_learning(get_market_data(), notify)
    except Exception as e:
        done("learning", f"échec : {e}")
        raise
    done("learning", "ok")
    return r


class Hub:
    """Clients connectés et relais des cours en direct. Le flux Binance n'est ouvert que si quelqu'un regarde."""

    def __init__(self):
        self.clients: dict[object, set[str]] = {}
        self.owners: dict[object, int] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        self.changed = asyncio.Event()
        self.stream_status = {"state": "idle", "symbols": 0, "since": None, "last_message": None, "error": ""}

    def add(self, ws, uid: int) -> None:
        self.clients[ws], self.owners[ws] = set(), uid
        self.loop = asyncio.get_running_loop()
        if self.publish not in listeners:
            listeners.append(self.publish)
        self.changed.set()

    def remove(self, ws) -> None:
        self.clients.pop(ws, None)
        self.owners.pop(ws, None)
        self.changed.set()

    def watch(self, ws, symbols: set[str]) -> None:
        self.clients[ws] = symbols
        self.changed.set()

    def publish(self, msg: dict, uid: int | None) -> None:
        """Appelé depuis le fil du moteur. Un événement personnel n'est envoyé qu'à son compte."""
        if self.loop and self.loop.is_running() and self.clients:
            asyncio.run_coroutine_threadsafe(self.broadcast(msg, uid), self.loop)

    async def replay(self, ws) -> None:
        """Dernières actions du moteur, pour que l'écran « En direct » ne s'ouvre pas vide."""
        mine = [m for m, uid in list(recent) if uid in (None, self.owners.get(ws))][-25:]
        await ws.send_text(json.dumps({"type": "replay", "items": mine}))

    async def broadcast(self, msg: dict, uid: int | None = None) -> None:
        text = json.dumps(msg)
        for ws in list(self.clients):
            if uid is not None and self.owners.get(ws) != uid:
                continue
            try:
                await asyncio.wait_for(ws.send_text(text), 5)
            except Exception:
                self.remove(ws)

    async def symbols(self) -> list[str]:
        uids = set(self.owners.values())

        def base():
            with acting(EVERYONE), session_scope() as s:
                mine = set(s.scalars(select(Position.symbol).where(Position.user_id.in_(uids)))) | set(s.scalars(select(Favorite.symbol).where(Favorite.user_id.in_(uids))))
                return set(s.scalars(select(Asset.symbol).where(Asset.provider == "binance", Asset.symbol.in_(mine))))
        asked = set().union(*self.clients.values()) if self.clients else set()
        return sorted((await asyncio.to_thread(base)) | {x for x in asked if x.endswith("USDT") and x.isalnum()})[:60]

    async def run(self, stop: asyncio.Event, url: str | None = None) -> None:
        url = url or get_settings().binance_ws
        delay = 1
        while not stop.is_set():
            if not self.clients:
                self.stream_status.update(state="idle", symbols=0, error="")
                self.changed.clear()
                try:
                    await asyncio.wait_for(self.changed.wait(), 30)
                except asyncio.TimeoutError:
                    pass
                continue
            syms = await self.symbols()
            if not syms:
                await asyncio.sleep(3)
                continue
            try:
                self.stream_status.update(state="connecting", symbols=len(syms))
                path = "/stream?streams=" + "/".join(f"{x.lower()}@miniTicker" for x in syms)
                async with websockets.connect(url + path, open_timeout=10, ping_interval=20, max_size=2**20) as up:
                    delay = 1
                    self.stream_status.update(state="open", since=utcnow().isoformat(), error="")
                    self.changed.clear()
                    while not stop.is_set() and self.clients:
                        raw = await asyncio.wait_for(up.recv(), 60)
                        d = json.loads(raw).get("data", {})
                        if d.get("e") == "24hrMiniTicker":
                            await self._tick(d)
                        if self.changed.is_set():
                            self.changed.clear()
                            if await self.symbols() != syms:
                                break  # nouvelle liste d'actifs : on se réabonne
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.stream_status.update(state="retry", error=f"{type(e).__name__}"[:120])
                log.warning("Flux Binance : %s, nouvel essai dans %s s", type(e).__name__, delay)
                await asyncio.sleep(delay)
                delay = min(60, delay * 2)

    async def _tick(self, d: dict) -> None:
        now = utcnow()
        at = min(datetime.fromtimestamp(d["E"] / 1000, tz=timezone.utc), now)
        q = Quote(d["s"], float(d["c"]), "USDT", at, now, "binance", True, float(d["o"]) or None, True)
        get_market_data().remember_quote(q, persist=False)
        self.stream_status["last_message"] = now.isoformat()
        await self.broadcast({"type": "quote", "symbol": q.symbol, "price": q.price, "as_of": at.isoformat(), "received_at": now.isoformat(),
                              "change": q.price / q.prev_close - 1 if q.prev_close else None, "provider": "binance", "realtime": True})


hub = Hub()
