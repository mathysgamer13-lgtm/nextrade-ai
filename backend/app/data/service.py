"""Accès unifié aux données : cache, secours entre fournisseurs, mise en pause après erreurs, taux de change."""
from __future__ import annotations

import io
import logging
import threading
import zlib
from datetime import datetime, timedelta

import httpx
import numpy as np
import pandas as pd
from sqlalchemy import select

from ..config import get_settings
from ..db import session_scope, upsert, utcnow
from ..models import Asset, CandleCache, ProviderStatus, QuoteRow
from .base import INTERVAL_SECONDS, OHLCV, CandleSet, DataError, NotFound, Provider, Quote, RateLimited
from .binance import BinanceProvider, KrakenProvider
from .yahoo import YahooProvider

log = logging.getLogger("nextrade.data")

# Intervalle d'analyse par marché.
ANALYSIS_INTERVAL = {"crypto": "4h"}
HISTORY_BARS = {"4h": 2200, "1d": 1500}
MINOR = {"GBp": ("GBP", 100.0), "GBX": ("GBP", 100.0), "ILA": ("ILS", 100.0), "ZAc": ("ZAR", 100.0)}
USD_TOKENS = {"USDT", "USDC"}


def analysis_interval(market: str) -> str:
    return ANALYSIS_INTERVAL.get(market, "1d")


def group_of(market: str) -> str:
    return "crypto" if market == "crypto" else "classic"


def encode(df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    np.savez(buf, ts=df.index.as_unit("s").asi8, v=df[OHLCV].to_numpy(dtype=np.float32 if len(df) > 4000 else np.float64))
    return zlib.compress(buf.getvalue(), 6)


def decode(blob: bytes) -> pd.DataFrame:
    z = np.load(io.BytesIO(zlib.decompress(blob)), allow_pickle=False)
    return pd.DataFrame(z["v"].astype(float), columns=OHLCV, index=pd.to_datetime(z["ts"], unit="s", utc=True))


class MarketData:
    """Point d'entrée unique. Toute donnée rendue provient d'un fournisseur réel et porte son heure."""

    def __init__(self, providers: dict[str, Provider] | None = None):
        self.providers: dict[str, Provider] = providers or {
            "binance": BinanceProvider(), "kraken": KrakenProvider(), "yahoo": YahooProvider()}
        self.fallback = {"binance": ["kraken"], "yahoo": [], "kraken": []}
        self._mem: dict[tuple[str, str], tuple[datetime, pd.DataFrame, str]] = {}
        self._quotes: dict[str, Quote] = {}
        self._fx: dict[str, tuple[datetime, float]] = {}
        self._cooldown: dict[str, datetime] = {}
        self._lock = threading.RLock()

    # --- Santé des fournisseurs ---------------------------------------------
    def _mark(self, provider: str, error: Exception | None) -> None:
        now = utcnow()
        with session_scope() as s:
            row = s.get(ProviderStatus, provider)
            if not row:
                row = ProviderStatus(provider=provider, failures=0)
                s.add(row)
            if error is None:
                if row.ok and row.last_ok_at and now - row.last_ok_at < timedelta(minutes=1):
                    return
                row.ok, row.last_ok_at, row.failures, row.cooldown_until = True, now, 0, None
                self._cooldown.pop(provider, None)
                return
            row.failures = (row.failures or 0) + 1
            row.last_error_at, row.last_error = now, str(error)[:300]
            wait = error.retry_after if isinstance(error, RateLimited) else 0
            if row.failures >= 4:
                wait = max(wait, min(1800, 30 * 2 ** (row.failures - 4)))
            if wait:
                row.cooldown_until = now + timedelta(seconds=wait)
                self._cooldown[provider] = row.cooldown_until
            row.ok = row.failures < 4 and not wait

    def available(self, provider: str) -> bool:
        until = self._cooldown.get(provider)
        return not until or until <= utcnow()

    def load_cooldowns(self) -> None:
        with session_scope() as s:
            for r in s.scalars(select(ProviderStatus)):
                if r.cooldown_until and r.cooldown_until > utcnow():
                    self._cooldown[r.provider] = r.cooldown_until

    def _try(self, provider: str, fn: str, *a, **kw):
        last: Exception | None = None
        for name in [provider, *self.fallback.get(provider, [])]:
            if not hasattr(self.providers.get(name), fn):
                continue  # le secours ne couvre pas toutes les fonctions (découverte, recherche)
            if not self.available(name):
                last = last or DataError(f"{name} en pause jusqu'à {self._cooldown[name]:%H:%M} UTC")
                continue
            try:
                out = getattr(self.providers[name], fn)(*a, **kw)
                self._mark(name, None)
                return out
            except NotFound as e:
                last = last or e
            except DataError as e:
                log.warning("%s %s %s : %s", name, fn, a[:1], e)
                self._mark(name, e)
                last = e
        raise last or DataError("Aucun fournisseur disponible")

    def call(self, provider: str, fn: str, *a, **kw):
        return self._try(provider, fn, *a, **kw)

    # --- Cours ----------------------------------------------------------------
    def remember_quote(self, q: Quote, persist: bool = True) -> None:
        with self._lock:
            old = self._quotes.get(q.symbol)
            if old and old.as_of > q.as_of:
                return
            if q.prev_close is None and old and old.prev_close and old.as_of.date() == q.as_of.date():
                q.prev_close = old.prev_close
            self._quotes[q.symbol] = q
        if persist:
            with session_scope() as s:
                upsert(s, QuoteRow, dict(symbol=q.symbol, price=q.price, currency=q.currency, prev_close=q.prev_close, as_of=q.as_of,
                                         received_at=q.received_at, provider=q.provider, realtime=q.realtime, market_open=q.market_open))

    def cached_quote(self, symbol: str) -> Quote | None:
        with self._lock:
            return self._quotes.get(symbol)

    def get_quote(self, symbol: str, provider: str, max_age: float = 20) -> Quote:
        q = self.cached_quote(symbol)
        if q and (utcnow() - q.received_at).total_seconds() <= max_age:
            return q
        q = self._try(provider, "quote", symbol)
        self.remember_quote(q)
        return q

    # --- Bougies ----------------------------------------------------------------
    def _fresh(self, fetched: datetime, df: pd.DataFrame, interval: str) -> bool:
        now, step = utcnow(), INTERVAL_SECONDS[interval]
        if df.empty:
            return (now - fetched).total_seconds() < 600
        next_close = df.index[-1].to_pydatetime() + timedelta(seconds=2 * step)
        if now < next_close and interval != "1d":
            return True
        # Marché fermé, jour férié ou journalier : on ne redemande pas plus d'une fois par demi-heure.
        return (now - fetched).total_seconds() < min(1800, step / 2)

    def get_candles(self, symbol: str, interval: str, provider: str, bars: int = 500) -> tuple[pd.DataFrame, str]:
        key = (symbol, interval)
        with self._lock:
            hit = self._mem.get(key)
        if hit is None:
            with session_scope() as s:
                row = s.get(CandleCache, key)
                if row:
                    hit = (row.fetched_at, decode(row.payload), row.provider)
        if hit and self._fresh(hit[0], hit[1], interval) and (len(hit[1]) >= bars * 0.9 or hit[2] != provider
                                                             or (utcnow() - hit[0]).total_seconds() < 1800):
            self._store_mem(key, hit)
            return hit[1].tail(bars), hit[2]

        want = max(bars, HISTORY_BARS.get(interval, 500))
        old = hit[1] if hit and hit[2] == provider and len(hit[1]) >= bars * 0.9 else None
        # Les cours ajustés (Yahoo) changent rétroactivement : on recharge tout plutôt que de recoller.
        incremental = old is not None and len(old) > 50 and provider == "binance"
        start = old.index[-1].to_pydatetime() if incremental else None
        try:
            cs: CandleSet = self._try(provider, "candles", symbol, interval, want, start)
        except DataError:
            if hit and len(hit[1]):
                return hit[1].tail(bars), hit[2]  # l'appelant contrôle l'âge de la dernière bougie
            raise
        df = cs.df
        if incremental and cs.provider == provider:
            df = pd.concat([old, df])
            df = df[~df.index.duplicated(keep="last")].sort_index().tail(want)
        if cs.quote:
            self.remember_quote(cs.quote)
        now = utcnow()
        self._store_mem(key, (now, df, cs.provider))
        if len(df) and interval in HISTORY_BARS:
            with session_scope() as s:
                upsert(s, CandleCache, dict(symbol=symbol, interval=interval, payload=encode(df), bars=len(df),
                                            last_ts=df.index[-1].to_pydatetime(), provider=cs.provider, fetched_at=now))
        return df.tail(bars), cs.provider

    def _store_mem(self, key, value) -> None:
        with self._lock:
            self._mem.pop(key, None)
            self._mem[key] = value
            while len(self._mem) > 160:  # mémoire bornée : instance gratuite de 512 Mo
                self._mem.pop(next(iter(self._mem)))

    def bars_since(self, symbol: str, market: str, provider: str, since: datetime) -> pd.DataFrame:
        """Bougies fines terminées et ouvertes après `since`, pour rejouer les stops après une coupure."""
        gap = (utcnow() - since).total_seconds()
        if market == "crypto":
            interval = "1m" if gap < 40_000 else "15m" if gap < 8 * 86400 else "1h"
        else:
            interval = "5m" if gap < 50 * 86400 else "1h"
        cs: CandleSet = self._try(provider, "candles", symbol, interval, 1000, since)
        if cs.quote:
            self.remember_quote(cs.quote)
        df = cs.df[cs.df.index >= pd.Timestamp(since)]
        df.attrs["step"] = INTERVAL_SECONDS[interval]
        return df

    # --- Taux de change ---------------------------------------------------------
    def fx_to_eur(self, currency: str) -> float:
        """Valeur en euros d'une unité de `currency`. Lève DataError si aucun taux récent n'existe."""
        if currency in MINOR:
            major, div = MINOR[currency]
            return self.fx_to_eur(major) / div
        if currency == "EUR":
            return 1.0
        hit = self._fx.get(currency)
        now = utcnow()
        if hit and now - hit[0] < timedelta(minutes=15):
            return hit[1]
        rate = None
        for source in (self._fx_market, self._fx_ecb):
            try:
                rate = source(currency)
                break
            except DataError as e:
                log.warning("Taux %s : %s", currency, e)
        if rate is None:
            if hit and now - hit[0] < timedelta(hours=24):
                return hit[1]
            raise DataError(f"Taux de change {currency}/EUR indisponible")
        self._fx[currency] = (now, rate)
        return rate

    def _fx_market(self, ccy: str) -> float:
        if ccy in USD_TOKENS:
            q = self.get_quote("EURUSDT", "binance", 600) if ccy == "USDT" else None
            if q is None:
                return self.fx_to_eur("USD")
            return 1 / q.price
        q = self.get_quote(f"EUR{ccy}=X", "yahoo", 900)
        if utcnow() - q.as_of > timedelta(days=4):
            raise DataError("taux trop ancien")
        return 1 / q.price

    def _fx_ecb(self, ccy: str) -> float:
        code = "USD" if ccy in USD_TOKENS else ccy
        try:
            r = httpx.get(f"{get_settings().frankfurter_rest}/latest", params={"base": "EUR", "symbols": code}, timeout=10)
            r.raise_for_status()
            rate = float(r.json()["rates"][code])
        except (httpx.HTTPError, KeyError, ValueError) as e:
            self._mark("frankfurter", DataError(f"Taux BCE indisponible ({type(e).__name__})"))
            raise DataError("taux de référence BCE indisponible") from e
        self._mark("frankfurter", None)
        return 1 / rate


_service: MarketData | None = None


def get_market_data() -> MarketData:
    global _service
    if _service is None:
        _service = MarketData()
    return _service


def set_market_data(m: MarketData | None) -> None:
    global _service
    _service = m


def asset_candles(asset: Asset, bars: int = 500, interval: str | None = None):
    return get_market_data().get_candles(asset.symbol, interval or analysis_interval(asset.market), asset.provider, bars)
