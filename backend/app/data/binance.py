"""Données publiques Binance (domaine « market data only », sans clé) et secours Kraken."""
from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pandas as pd

from ..config import get_settings
from ..db import utcnow
from .base import (INTERVAL_SECONDS, OHLCV, AssetInfo, CandleSet, DataError, NotFound, Quote, RateLimited,
                   RateLimiter, clean_candles)

# Jetons indexés sur une monnaie : aucun intérêt directionnel.
STABLES = {"USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDP", "EUR", "EURI", "AEUR", "USD1", "XUSD", "USDE", "PAXG",
           "GBP", "BFUSD", "RLUSD", "USDS", "UST", "USTC", "PYUSD"}
NAMES = {"BTC": "Bitcoin", "ETH": "Ethereum", "SOL": "Solana", "BNB": "BNB", "XRP": "XRP", "DOGE": "Dogecoin",
         "ADA": "Cardano", "AVAX": "Avalanche", "LINK": "Chainlink", "DOT": "Polkadot", "LTC": "Litecoin",
         "TRX": "TRON", "BCH": "Bitcoin Cash", "NEAR": "NEAR Protocol", "UNI": "Uniswap", "ATOM": "Cosmos",
         "XLM": "Stellar", "AAVE": "Aave", "SUI": "Sui", "TON": "Toncoin", "SHIB": "Shiba Inu", "PEPE": "Pepe"}


def _ms(v) -> datetime:
    return datetime.fromtimestamp(float(v) / 1000, tz=timezone.utc)


class BinanceProvider:
    name = "binance"

    def __init__(self, client: httpx.Client | None = None):
        self.http = client or httpx.Client(base_url=get_settings().binance_rest, timeout=15)
        self.limiter = RateLimiter(per_second=8, burst=12)

    def _get(self, path: str, **params):
        self.limiter.acquire()
        try:
            r = self.http.get(path, params=params)
        except httpx.HTTPError as e:
            raise DataError(f"Binance injoignable ({type(e).__name__})") from e
        if r.status_code in (418, 429):
            raise RateLimited("Limite de requêtes Binance atteinte", float(r.headers.get("retry-after") or 60))
        if r.status_code == 400:
            raise NotFound("Paire inconnue de Binance")
        if r.status_code != 200:
            raise DataError(f"Binance a répondu {r.status_code}")
        return r.json()

    def candles(self, symbol, interval, limit, start=None) -> CandleSet:
        step = INTERVAL_SECONDS[interval]
        now = utcnow()
        begin = int((start or now).timestamp() * 1000) if start else int((now.timestamp() - (limit + 1) * step) * 1000)
        rows: list[list] = []
        while len(rows) < 12_000:
            page = self._get("/api/v3/klines", symbol=symbol, interval=interval, startTime=begin, limit=1000)
            rows += page
            if len(page) < 1000:
                break
            begin = page[-1][0] + step * 1000
        if not rows:
            return CandleSet(pd.DataFrame(columns=OHLCV, index=pd.DatetimeIndex([], tz="UTC")), self.name)
        last = rows[-1]
        quote = None
        if _ms(last[6]) >= now:  # bougie en cours : elle donne le dernier prix mais n'est pas analysée
            quote = Quote(symbol, float(last[4]), _ccy(symbol), now, now, self.name, True, None, True)
            rows = rows[:-1]
        df = pd.DataFrame([r[1:6] for r in rows], columns=OHLCV,
                          index=pd.to_datetime([r[0] for r in rows], unit="ms", utc=True))
        return CandleSet(clean_candles(df), self.name, quote)

    def quote(self, symbol) -> Quote:
        return self._quote(self._get("/api/v3/ticker/24hr", symbol=symbol))

    def _quote(self, d: dict) -> Quote:
        now = utcnow()
        price = float(d["lastPrice"])
        if price <= 0:
            raise DataError("Prix nul reçu de Binance")
        opened = float(d["openPrice"])
        # closeTime = fin de la fenêtre glissante de 24 h, donc l'heure du prix.
        return Quote(d["symbol"], price, _ccy(d["symbol"]), min(_ms(d["closeTime"]), now), now, self.name, True,
                     opened if opened > 0 else None, True)

    def discover(self, top: int = 80) -> list[AssetInfo]:
        out = []
        for d in self._get("/api/v3/ticker/24hr", type="MINI"):
            sym = d["symbol"]
            if not sym.endswith("USDT"):
                continue
            base = sym[:-4]
            if base in STABLES or base.endswith(("UP", "DOWN", "BULL", "BEAR")) and len(base) > 5:
                continue
            turnover = float(d["quoteVolume"])
            if turnover <= 0 or float(d["lastPrice"]) <= 0 or (utcnow() - _ms(d["closeTime"])).days >= 1:
                continue
            out.append(AssetInfo(sym, NAMES.get(base, base), "crypto", "USDT", "Binance", self.name,
                                 "Volume 24 h Binance", True, turnover, self._quote(d)))
        out.sort(key=lambda a: a.turnover or 0, reverse=True)
        return out[:top]


def _ccy(symbol: str) -> str:
    for c in ("USDT", "USDC", "EUR", "BTC"):
        if symbol.endswith(c):
            return c
    return "USDT"


class KrakenProvider:
    """Secours crypto : mêmes paires USDT, historique limité à 720 bougies."""

    name = "kraken"
    _ALIAS = {"BTC": "XBT", "DOGE": "XDG"}

    def __init__(self, client: httpx.Client | None = None):
        self.http = client or httpx.Client(base_url=get_settings().kraken_rest, timeout=15)
        self.limiter = RateLimiter(per_second=0.8, burst=3)

    def _pair(self, symbol: str) -> str:
        if not symbol.endswith("USDT"):
            raise NotFound("Paire absente de Kraken")
        base = symbol[:-4]
        return self._ALIAS.get(base, base) + "USDT"

    def _get(self, path: str, **params):
        self.limiter.acquire()
        try:
            r = self.http.get(path, params=params)
            r.raise_for_status()
            d = r.json()
        except httpx.HTTPError as e:
            raise DataError(f"Kraken injoignable ({type(e).__name__})") from e
        if d.get("error"):
            msg = "; ".join(d["error"])
            if "Rate limit" in msg or "Too many" in msg:
                raise RateLimited("Limite de requêtes Kraken atteinte")
            if "Unknown asset pair" in msg:
                raise NotFound("Paire absente de Kraken")
            raise DataError(f"Kraken : {msg}"[:200])
        return next(v for k, v in d["result"].items() if k != "last")

    def candles(self, symbol, interval, limit, start=None) -> CandleSet:
        step = INTERVAL_SECONDS[interval]
        params = {"since": int(start.timestamp()) - 1} if start else {}
        rows = self._get("/0/public/OHLC", pair=self._pair(symbol), interval=step // 60, **params)
        now = utcnow()
        quote = None
        if rows and rows[-1][0] + step > now.timestamp():
            quote = Quote(symbol, float(rows[-1][4]), "USDT", now, now, self.name, True, None, True)
            rows = rows[:-1]
        df = pd.DataFrame([[r[1], r[2], r[3], r[4], r[6]] for r in rows], columns=OHLCV,
                          index=pd.to_datetime([r[0] for r in rows], unit="s", utc=True))
        return CandleSet(clean_candles(df).tail(limit), self.name, quote)

    def quote(self, symbol) -> Quote:
        d = self._get("/0/public/Ticker", pair=self._pair(symbol))
        now = utcnow()
        return Quote(symbol, float(d["c"][0]), "USDT", now, now, self.name, True, float(d["o"]) or None, True)
