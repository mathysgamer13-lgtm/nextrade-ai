"""Types communs, limiteur de débit et erreurs des fournisseurs de données."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import pandas as pd

INTERVAL_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
OHLCV = ["open", "high", "low", "close", "volume"]


class DataError(Exception):
    """Donnée indisponible ou incohérente."""


class RateLimited(DataError):
    def __init__(self, msg: str, retry_after: float = 60):
        super().__init__(msg)
        self.retry_after = retry_after


class NotFound(DataError):
    """Le fournisseur fonctionne mais ne connaît pas cet actif."""


@dataclass(slots=True)
class Quote:
    symbol: str
    price: float
    currency: str
    as_of: datetime
    received_at: datetime
    provider: str
    realtime: bool
    prev_close: float | None = None
    market_open: bool | None = None

    @property
    def age_seconds(self) -> float:
        return max(0.0, (self.received_at - self.as_of).total_seconds())


@dataclass(slots=True)
class AssetInfo:
    symbol: str
    name: str
    market: str
    currency: str
    exchange: str
    provider: str
    source: str
    tradable: bool = True
    turnover: float | None = None  # volume quotidien moyen dans la devise de cotation
    quote: Quote | None = None


@dataclass(slots=True)
class CandleSet:
    """Bougies TERMINÉES uniquement, indexées par heure d'ouverture UTC."""

    df: pd.DataFrame
    provider: str
    quote: Quote | None = None


class Provider(Protocol):
    name: str

    def candles(self, symbol: str, interval: str, limit: int, start: datetime | None = None) -> CandleSet: ...
    def quote(self, symbol: str) -> Quote: ...


class RateLimiter:
    """Seau à jetons : lisse les appels pour rester sous les limites des fournisseurs."""

    def __init__(self, per_second: float, burst: int):
        self.rate, self.capacity = per_second, float(burst)
        self.tokens, self.at = float(burst), time.monotonic()
        self.lock = threading.Lock()

    def acquire(self) -> None:
        with self.lock:
            now = time.monotonic()
            self.tokens = min(self.capacity, self.tokens + (now - self.at) * self.rate)
            self.at = now
            self.tokens -= 1
            wait = -self.tokens / self.rate if self.tokens < 0 else 0.0
        if wait:
            time.sleep(wait)


def clean_candles(df: pd.DataFrame) -> pd.DataFrame:
    """Écarte les lignes invalides, dédoublonne et trie. Ne fabrique jamais de valeur."""
    if df.empty:
        return df
    df = df[OHLCV].astype(float)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    ok = df[["open", "high", "low", "close"]].gt(0).all(axis=1) & df["close"].notna()
    df = df[ok].copy()
    df["volume"] = df["volume"].fillna(0.0)
    # Arrondis du fournisseur : le haut et le bas doivent encadrer l'ouverture et la clôture.
    df["high"] = df[["open", "high", "low", "close"]].max(axis=1)
    df["low"] = df[["open", "high", "low", "close"]].min(axis=1)
    return df
