"""Yahoo Finance via yfinance : actions, ETF, devises, matières premières et indices.

Yahoo n'a pas d'API officielle et retarde de nombreuses places (souvent 15 minutes). Les cours sont donc
toujours marqués « différés » et l'heure affichée est celle du marché, pas celle de la réception.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import yfinance as yf
from yfinance.exceptions import YFException, YFRateLimitError

from ..db import utcnow
from .base import (INTERVAL_SECONDS, OHLCV, AssetInfo, CandleSet, DataError, NotFound, Quote, RateLimited,
                   RateLimiter, clean_candles)

UNCLEAR = "Yahoo ne répond pas ou ne reconnaît pas cet actif"
TYPES = {"EQUITY": "stock", "ETF": "etf", "CURRENCY": "forex", "FUTURE": "commodity", "INDEX": "index"}
_MAX_DAYS = {"1m": 6, "5m": 58, "15m": 58, "1h": 720, "1d": 3650}

# Régions parcourues par le moteur de découverte (filtres officiels du screener Yahoo).
REGIONS = ["us", "fr", "de", "gb", "nl", "ch", "es", "it", "se", "jp", "hk", "ca", "au", "in", "kr"]
ETF_SCREENS = ["top_etfs_us", "technology_etfs", "bond_etfs"]
STOCK_SCREENS = ["most_actives", "day_gainers", "undervalued_large_caps", "growth_technology_stocks"]


def _utc(v) -> datetime | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v, tz=timezone.utc)
    t = pd.Timestamp(v)
    return (t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")).to_pydatetime()


class YahooProvider:
    name = "yahoo"

    def __init__(self):
        self.limiter = RateLimiter(per_second=1.5, burst=4)

    def _call(self, fn, *a, **kw):
        self.limiter.acquire()
        try:
            return fn(*a, **kw)
        except YFRateLimitError as e:
            raise RateLimited("Yahoo limite temporairement les requêtes de ce serveur", 900) from e
        except YFException as e:
            text = str(e)
            if "no timezone found" in text:
                # yfinance emploie ce message pour un symbole inconnu COMME pour une panne réseau : on ne peut pas conclure.
                raise DataError(UNCLEAR) from e
            if "delisted" in text or "No data found" in text or "not found" in text.lower():
                raise NotFound(f"Aucune donnée Yahoo : {text[:120]}") from e
            raise DataError(f"Yahoo : {text[:160]}") from e
        except Exception as e:  # yfinance laisse remonter des erreurs réseau et d'analyse variées
            if "429" in str(e) or "Too Many Requests" in str(e):
                raise RateLimited("Yahoo limite temporairement les requêtes de ce serveur", 900) from e
            raise DataError(f"Yahoo injoignable ({type(e).__name__})") from e

    def _history(self, symbol: str, interval: str, start: datetime):
        t = yf.Ticker(symbol)
        # auto_adjust : dividendes et divisions intégrés, sinon une division ressemblerait à un krach.
        df = self._call(t.history, start=start, interval=interval, auto_adjust=True, actions=False,
                        prepost=False, timeout=20, raise_errors=True)
        return df, t.history_metadata or {}

    def candles(self, symbol, interval, limit, start=None) -> CandleSet:
        base = "1h" if interval == "4h" else interval
        now = utcnow()
        per_day = 1 if base == "1d" else 7 * 3600 / INTERVAL_SECONDS[base]
        mult = 4 if interval == "4h" else 1
        days = min(_MAX_DAYS[base], int(limit * mult / per_day * 1.5) + 7)
        begin = max(start, now - timedelta(days=_MAX_DAYS[base])) if start else now - timedelta(days=days)
        df, meta = self._history(symbol, base, begin)
        quote = self._quote(symbol, meta)
        if df.empty:
            return CandleSet(pd.DataFrame(columns=OHLCV, index=pd.DatetimeIndex([], tz="UTC")), self.name, quote)
        df = df.rename(columns=str.lower)
        idx = pd.DatetimeIndex(df.index)
        if interval == "1d":
            # Yahoo date une journée à minuit, heure locale : on garde la DATE locale, sinon Paris glisserait à la veille en UTC.
            df.index = idx.tz_localize(None).normalize().tz_localize("UTC")
        else:
            df.index = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
        df = clean_candles(df)
        df = self._drop_open_bar(df, base, meta, quote, now)
        if interval == "4h":
            df = df.resample("4h").agg({"open": "first", "high": "max", "low": "min", "close": "last",
                                        "volume": "sum"}).dropna()
            if len(df) and df.index[-1] + timedelta(hours=4) > quote.as_of:
                df = df.iloc[:-1]
        return CandleSet(df if start else df.tail(limit), self.name, quote)

    @staticmethod
    def _drop_open_bar(df, interval, meta, quote: Quote, now: datetime):
        """Retire la bougie en cours, pour ne jamais analyser une clôture provisoire."""
        if df.empty:
            return df
        last = df.index[-1].to_pydatetime()
        if interval != "1d":
            # L'heure de référence est celle du dernier prix reçu (données différées).
            closed = last + timedelta(seconds=INTERVAL_SECONDS[interval]) <= min(now, quote.as_of + timedelta(seconds=1))
            return df if closed or now - last > timedelta(hours=6) else df.iloc[:-1]
        regular = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
        start, end = _utc(regular.get("start")), _utc(regular.get("end"))
        if start and end:
            session = pd.Timestamp(start).tz_convert(meta.get("exchangeTimezoneName") or "UTC").date()
            # Séance du jour non terminée (avec une marge pour la publication de la clôture).
            return df.iloc[:-1] if last.date() >= session and now < end + timedelta(minutes=20) else df
        return df.iloc[:-1] if now - last < timedelta(hours=24) else df

    def _quote(self, symbol: str, meta: dict) -> Quote:
        price, at = meta.get("regularMarketPrice"), _utc(meta.get("regularMarketTime"))
        if not price or price <= 0 or not at:
            raise DataError("Yahoo n'a pas fourni de prix daté")
        now = utcnow()
        regular = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
        start, end = _utc(regular.get("start")), _utc(regular.get("end"))
        is_open = bool(start <= now < end and now - at < timedelta(minutes=45)) if start and end else None
        pct = meta.get("regularMarketChangePercent")
        prev = meta.get("previousClose") or (price / (1 + pct / 100) if pct is not None else None)
        return Quote(symbol, float(price), meta.get("currency") or "USD", min(at, now), now, self.name, False,
                     float(prev) if prev else None, is_open)

    def quote(self, symbol) -> Quote:
        _, meta = self._history(symbol, "1d", utcnow() - timedelta(days=7))
        return self._quote(symbol, meta)

    def split_ratio(self, symbol: str, since: datetime) -> float:
        """Produit des divisions d'actions postérieures à `since` (2,0 pour une division par deux)."""
        t = yf.Ticker(symbol)
        df = self._call(t.history, start=since - timedelta(days=4), interval="1d", auto_adjust=True, actions=True, timeout=20, raise_errors=True)
        ratio = 1.0
        for ts, x in df.get("Stock Splits", pd.Series(dtype=float)).items():
            if x and x > 0 and pd.Timestamp(ts).date() > since.date():
                ratio *= float(x)
        return ratio

    # --- Découverte ----------------------------------------------------------
    def _from_screen(self, q: dict, source: str) -> AssetInfo | None:
        market = TYPES.get(q.get("quoteType", ""))
        price, vol = q.get("regularMarketPrice"), q.get("averageDailyVolume3Month")
        if market not in ("stock", "etf") or not price or not q.get("symbol"):
            return None
        ccy = q.get("currency") or "USD"
        at, now = _utc(q.get("regularMarketTime")), utcnow()
        state = q.get("marketState")
        quote = Quote(q["symbol"], float(price), ccy, min(at, now), now, self.name, False,
                      q.get("regularMarketPreviousClose"), None if state is None else state == "REGULAR") if at else None
        return AssetInfo(q["symbol"], (q.get("longName") or q.get("shortName") or q["symbol"])[:200], market, ccy,
                         (q.get("fullExchangeName") or q.get("exchange") or "")[:60], self.name, source, True,
                         float(price) * vol if vol else None, quote)

    def discover_screen(self, name: str, count: int = 25) -> list[AssetInfo]:
        res = self._call(yf.screen, name, count=count)
        return [a for q in (res or {}).get("quotes", []) if (a := self._from_screen(q, f"Yahoo · {name}"))]

    def discover_region(self, region: str, count: int = 20) -> list[AssetInfo]:
        q = yf.EquityQuery("and", [
            yf.EquityQuery("eq", ["region", region]),
            yf.EquityQuery("gt", ["intradaymarketcap", 2_000_000_000]),
            yf.EquityQuery("gt", ["avgdailyvol3m", 50_000]),
        ])
        res = self._call(yf.screen, q, size=count, sortField="intradaymarketcap", sortAsc=False)
        return [a for r in (res or {}).get("quotes", []) if (a := self._from_screen(r, f"Yahoo · région {region}"))]

    def search(self, text: str, count: int = 10) -> list[AssetInfo]:
        res = self._call(yf.Search, text, max_results=count, news_count=0, lists_count=0, recommended=0)
        out = []
        for q in res.quotes:
            market = TYPES.get(q.get("quoteType", ""))
            if market and q.get("symbol"):
                out.append(AssetInfo(q["symbol"], (q.get("longname") or q.get("shortname") or q["symbol"])[:200], market,
                                     "", (q.get("exchDisp") or q.get("exchange") or "")[:60], self.name, "Recherche",
                                     market != "index"))
        return out
