"""Serveur de vérification de l'interface, avec des cours SIMULÉS. Réservé aux tests : python -m tests.e2e_server [port] [base]"""
import os
import sys

port, db = int(sys.argv[1]) if len(sys.argv) > 1 else 8123, sys.argv[2] if len(sys.argv) > 2 else "/tmp/e2e.db"
os.environ.update(DATABASE_URL=f"sqlite:///{db}", ENVIRONMENT="development", ENGINE_EMBEDDED="true", SETUP_TOKEN="jeton-installation", ENGINE_INTERVAL_SECONDS="60", SCAN_BUDGET="60")

import httpx  # noqa: E402
import uvicorn  # noqa: E402

from app import models  # noqa: E402,F401
from app.data import service  # noqa: E402
from app.db import Base, get_engine  # noqa: E402

from .fakes import FakeProvider, walk  # noqa: E402


class Sim(FakeProvider):
    def frame(self, symbol, interval):
        key = (symbol, interval)
        if key not in self.frames and interval in ("15m", "1h"):
            self.frames[key] = walk(symbol, interval, 900, vol=0.004)
        return super().frame(symbol, interval)


Base.metadata.create_all(get_engine())
service.set_market_data(service.MarketData({n: Sim(n) for n in ("binance", "kraken", "yahoo")}))
from app.courtier import desk  # noqa: E402
from app.courtier.t212 import T212  # noqa: E402
from app.main import app  # noqa: E402

from .fake_t212 import Fake  # noqa: E402

broker = httpx.Client(base_url="https://simule/api/v0", transport=httpx.MockTransport(Fake()))
desk.factory = lambda mode, key, secret: T212(mode, key, secret, broker)

uvicorn.run(app, port=port, log_level="warning")
