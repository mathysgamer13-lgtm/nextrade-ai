"""Fournisseur simulé, réservé aux tests. Il n'est importé par aucun fichier de l'application."""
from __future__ import annotations

import zlib
from datetime import timedelta

import numpy as np
import pandas as pd

from app.data.base import INTERVAL_SECONDS, AssetInfo, CandleSet, DataError, NotFound, Quote
from app.db import utcnow

FX = {"EURUSD=X": 1.10, "EURGBP=X": 0.85, "EURJPY=X": 160.0, "EURCHF=X": 0.95, "EURUSDT": 1.10, "EURHKD=X": 8.6, "EURKRW=X": 1500.0, "EURSEK=X": 11.2, "EURCAD=X": 1.5}
CCY = {"MC.PA": "EUR", "SHEL.L": "GBp", "7203.T": "JPY"}


def walk(symbol: str, interval: str, bars: int, drift=0.0004, vol=0.012, end=None) -> pd.DataFrame:
    step = INTERVAL_SECONDS[interval]
    now = int((end or utcnow()).timestamp())
    last = now // step * step - step  # dernière bougie terminée
    if interval == "1d":
        last = now // 86400 * 86400 - 86400
    rng = np.random.default_rng(zlib.crc32(symbol.encode()))
    close = 100 * np.exp(np.cumsum(rng.normal(drift, vol, bars)))
    open_ = np.r_[close[0], close[:-1]] * (1 + rng.normal(0, vol / 8, bars))
    hi, lo = np.maximum(open_, close) * (1 + abs(rng.normal(0, vol / 3, bars))), np.minimum(open_, close) * (1 - abs(rng.normal(0, vol / 3, bars)))
    v = rng.lognormal(13, 0.4, bars)
    return pd.DataFrame({"open": open_, "high": hi, "low": lo, "close": close, "volume": v},
                        index=pd.to_datetime([last - step * (bars - 1 - i) for i in range(bars)], unit="s", utc=True))


class FakeProvider:
    def __init__(self, name: str):
        self.name = name
        self.frames: dict[tuple[str, str], pd.DataFrame] = {}
        self.prices: dict[str, float] = {}
        self.quote_kw: dict[str, dict] = {}
        self.error: Exception | None = None
        self.calls: list[tuple] = []

    def frame(self, symbol, interval):
        key = (symbol, interval)
        if key not in self.frames:
            if interval in ("1d", "4h"):
                self.frames[key] = walk(symbol, interval, 1500)
            else:
                self.frames[key] = pd.DataFrame(columns=["open", "high", "low", "close", "volume"], index=pd.DatetimeIndex([], tz="UTC"), dtype=float)
        return self.frames[key]

    def price(self, symbol) -> float:
        if symbol in self.prices:
            return self.prices[symbol]
        if symbol in FX:
            return FX[symbol]
        return float(self.frame(symbol, "4h" if self.name in ("binance", "kraken") else "1d")["close"].iloc[-1])

    def _check(self, *call):
        self.calls.append(call)
        if self.error:
            raise self.error

    def quote(self, symbol):
        self._check("quote", symbol)
        if symbol == "INCONNU":
            raise NotFound("inconnu")
        now = utcnow()
        crypto = self.name in ("binance", "kraken")
        ccy = CCY.get(symbol, "USDT" if crypto else symbol[3:6] if symbol.endswith("=X") else "USD")
        p = self.price(symbol)
        kw = dict(as_of=now if crypto else now - timedelta(minutes=15), realtime=crypto, market_open=True, prev_close=p / 1.01) | self.quote_kw.get(symbol, {})
        return Quote(symbol, p, ccy, received_at=now, provider=self.name, **kw)

    def candles(self, symbol, interval, limit, start=None):
        self._check("candles", symbol, interval)
        df = self.frame(symbol, interval)
        df = df[df.index >= pd.Timestamp(start)] if start is not None else df.tail(limit)
        return CandleSet(df.copy(), self.name, self.quote(symbol))

    def discover(self, top=80):
        self._check("discover")
        return [AssetInfo(f"{b}USDT", b, "crypto", "USDT", "Binance", "binance", "Volume 24 h Binance", True, 5e7, self.quote(f"{b}USDT")) for b in ("BTC", "ETH", "SOL", "SUI", "NEAR")]

    def discover_screen(self, name, count=25):
        self._check("screen", name)
        return [AssetInfo("AMD", "AMD", "stock", "USD", "Nasdaq", "yahoo", f"Yahoo · {name}", True, 8e9)]

    def discover_region(self, region, count=20):
        self._check("region", region)
        return [AssetInfo("OR.PA", "L'Oréal", "stock", "EUR", "Paris", "yahoo", f"Yahoo · région {region}", True, 2e8)]

    def search(self, text, count=10):
        self._check("search", text)
        if text == "panne":
            raise DataError("panne")
        return [AssetInfo("RMS.PA", "Hermès", "stock", "", "Paris", "yahoo", "Recherche")] if text.startswith("herm") else []
