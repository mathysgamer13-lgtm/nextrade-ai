"""Moteur de découverte des actifs."""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import session_scope, utcnow
from ..models import Asset, ScheduledJob
from . import seeds
from .base import AssetInfo, DataError, NotFound
from .service import MarketData
from .yahoo import ETF_SCREENS, REGIONS, STOCK_SCREENS

log = logging.getLogger("nextrade.universe")


def upsert(s: Session, md: MarketData, infos: list[AssetInfo]) -> int:
    new = 0
    for a in infos:
        turnover = None
        if a.turnover:
            try:
                turnover = a.turnover * md.fx_to_eur(a.currency)
            except DataError:
                pass
        row = s.get(Asset, a.symbol)
        if row is None:
            s.add(Asset(symbol=a.symbol, name=a.name, market=a.market, currency=a.currency, exchange=a.exchange,
                        provider=a.provider, tradable=a.tradable, turnover_eur=turnover, source=a.source))
            new += 1
        else:
            row.name, row.last_seen_at, row.active = a.name or row.name, utcnow(), True
            row.currency = a.currency or row.currency
            row.exchange = a.exchange or row.exchange
            if turnover:
                row.turnover_eur = turnover
    s.flush()
    return new


def seed(md: MarketData) -> int:
    """Amorçage : crée les symboles connus, sans aucun prix."""
    infos: list[AssetInfo] = []
    for sym, (name, ccy) in seeds.FOREX.items():
        infos.append(AssetInfo(sym, name, "forex", ccy, "Marché des changes", "yahoo", "Liste de référence"))
    for sym, name in seeds.COMMODITIES.items():
        infos.append(AssetInfo(sym, name, "commodity", "USD", "Contrat à terme", "yahoo", "Liste de référence"))
    for sym, (name, ccy) in seeds.INDICES.items():
        infos.append(AssetInfo(sym, name, "index", ccy, "Indice", "yahoo", "Liste de référence", tradable=False))
    for market, table in (("stock", seeds.STOCKS), ("etf", seeds.ETFS)):
        for sym, (name, ccy) in table.items():
            infos.append(AssetInfo(sym, name, market, ccy, "", "yahoo", "Liste d'amorçage"))
    from .binance import NAMES
    for sym in seeds.CRYPTO:
        infos.append(AssetInfo(sym, NAMES.get(sym[:-4], sym[:-4]), "crypto", "USDT", "Binance", "binance", "Liste d'amorçage"))
    with session_scope() as s:
        known = set(s.scalars(select(Asset.symbol)))
        return upsert(s, md, [i for i in infos if i.symbol not in known])


def discover(md: MarketData, yahoo_steps: int = 3) -> dict:
    """Une étape de découverte : toutes les cryptos, puis quelques listes Yahoo à tour de rôle."""
    stats = {"new": 0, "errors": []}

    def run(label, provider, fn, *a):
        try:
            infos = md.call(provider, fn, *a)
        except (NotFound, DataError) as e:
            stats["errors"].append(f"{label} : {e}")
            return
        with session_scope() as s:
            stats["new"] += upsert(s, md, infos)
        for i in infos:
            if i.quote:
                md.remember_quote(i.quote)

    run("Binance", "binance", "discover", 150)
    plan = [("discover_screen", x) for x in STOCK_SCREENS + ETF_SCREENS] + [("discover_region", r) for r in REGIONS]
    with session_scope() as s:
        job = s.get(ScheduledJob, "universe_cursor") or ScheduledJob(name="universe_cursor", last_status="0")
        cursor = int(job.last_status or 0) if (job.last_status or "0").isdigit() else 0
        job.last_status, job.last_run_at = str((cursor + yahoo_steps) % len(plan)), utcnow()
        s.add(job)
    for i in range(yahoo_steps):
        fn, arg = plan[(cursor + i) % len(plan)]
        run(f"Yahoo {arg}", "yahoo", fn, arg)
    return stats


def search(md: MarketData, text: str, limit: int = 20) -> tuple[list[str], str | None]:
    """Recherche locale, complétée par Yahoo. Rend les symboles et l'éventuelle erreur du fournisseur."""
    like = f"%{text.replace('%', '').replace('_', '')}%"
    error = None
    with session_scope() as s:
        local = list(s.scalars(select(Asset.symbol).where(Asset.symbol.ilike(like) | Asset.name.ilike(like))
                               .order_by(Asset.turnover_eur.desc().nulls_last()).limit(limit)))
    try:
        found = md.call("yahoo", "search", text)
        for a in found:
            if not a.currency:
                try:
                    q = md.get_quote(a.symbol, "yahoo", 3600)
                    a.currency, a.quote = q.currency, q
                except DataError:
                    continue
        found = [a for a in found if a.currency]
        with session_scope() as s:
            upsert(s, md, found)
        local += [a.symbol for a in found if a.symbol not in local]
    except DataError as e:
        error = str(e)
    return local[:limit], error
