import asyncio
import json
import time

import websockets

from app.engine.loop import Hub
from app.models import Favorite
from app.db import session_scope


class Client:
    def __init__(self):
        self.got = []

    async def send_text(self, t):
        self.got.append(json.loads(t))


def test_flux_binance_reconnexion_et_relais(seeded):
    """Serveur WebSocket local au format Binance : coupe la première connexion, puis envoie un cours."""
    with session_scope() as s:
        s.add(Favorite(symbol="BTCUSDT"))

    async def main():
        paths = []

        async def handler(ws):
            paths.append(ws.request.path)
            if len(paths) == 1:
                return  # coupure immédiate
            await ws.send(json.dumps({"stream": "btcusdt@miniTicker", "data": {"e": "24hrMiniTicker", "E": int(time.time() * 1000), "s": "BTCUSDT", "c": "45144.97", "o": "44032.08"}}))
            await asyncio.sleep(3)
        async with websockets.serve(handler, "127.0.0.1", 0) as srv:
            port = srv.sockets[0].getsockname()[1]
            hub, stop, c = Hub(), asyncio.Event(), Client()
            task = asyncio.create_task(hub.run(stop, f"ws://127.0.0.1:{port}"))
            await asyncio.sleep(0.2)
            assert not paths  # personne ne regarde : aucune connexion
            hub.add(c, 1)
            for _ in range(60):
                await asyncio.sleep(0.1)
                if c.got:
                    break
            stop.set(); task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            assert len(paths) == 2 and "btcusdt@miniTicker" in paths[0]
            assert c.got[0]["price"] == 45144.97 and c.got[0]["realtime"] and abs(c.got[0]["change"] - 0.02527) < 1e-4
    asyncio.run(main())
    assert seeded.cached_quote("BTCUSDT").price == 45144.97
