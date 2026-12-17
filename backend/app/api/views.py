"""Mise en forme des objets rendus à l'application."""
from __future__ import annotations

from ..data.service import get_market_data
from ..db import utcnow
from ..models import Analysis, Asset, QuoteRow, Trade


def quote_view(symbol: str, row: QuoteRow | None) -> dict | None:
    """Cours avec son heure, son fournisseur et un statut honnête : live, delayed, closed ou stale."""
    q = get_market_data().cached_quote(symbol)
    if row is not None and (q is None or row.as_of > q.as_of):
        q = row
    if q is None:
        return None
    age = max(0.0, (utcnow() - q.as_of).total_seconds())
    if q.market_open is False:
        status = "closed"
    elif q.realtime:
        status = "live" if age <= 120 else "stale"
    else:
        status = "delayed" if age <= 45 * 60 else "stale"
    return {"price": q.price, "currency": q.currency, "change": q.price / q.prev_close - 1 if q.prev_close else None, "as_of": q.as_of.isoformat(),
            "received_at": q.received_at.isoformat(), "provider": q.provider, "realtime": q.realtime, "age_seconds": round(age), "status": status}


def asset_view(a: Asset, quote: QuoteRow | None, an: Analysis | None, fav: bool) -> dict:
    return {"symbol": a.symbol, "name": a.name, "market": a.market, "currency": a.currency, "exchange": a.exchange, "provider": a.provider,
            "tradable": a.tradable, "turnover_eur": a.turnover_eur, "source": a.source, "favorite": fav, "quote": quote_view(a.symbol, quote),
            "analysis": None if an is None else {"score": an.score, "verdict": an.verdict, "regime": an.regime, "best_strategy": an.best_strategy, "bar_ts": an.bar_ts.isoformat()}}


def analysis_view(an: Analysis) -> dict:
    return {c: getattr(an, c) for c in ("id", "symbol", "market", "interval", "price", "regime", "score", "verdict", "best_strategy", "indicators", "signals", "components", "ml")} | {
        "bar_ts": an.bar_ts.isoformat(), "created_at": an.created_at.isoformat()}


def trade_view(t: Trade, name: str = "") -> dict:
    out = {c.name: getattr(t, c.name) for c in Trade.__table__.columns if c.name != "client_order_id"}
    out["executed_at"] = t.executed_at.isoformat()
    out["quote_as_of"] = t.quote_as_of.isoformat() if t.quote_as_of else None
    return out | {"name": name or t.symbol}
