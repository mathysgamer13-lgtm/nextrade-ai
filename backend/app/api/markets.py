from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..brain import indicators as ind
from ..brain.market import asset_result, latest_analyses, load_context, store
from ..data import universe
from ..data.base import DataError
from ..data.service import get_market_data, group_of
from ..db import get_db, session_scope, utcnow
from ..engine.cycle import opportunities
from ..models import Asset, Favorite, Position, QuoteRow, Trade, User
from ..security import current_user
from ..tenant import current_uid
from .views import analysis_view, asset_view, quote_view, trade_view

router = APIRouter(prefix="/api", tags=["marchés"], dependencies=[Depends(current_user)])
Market = Literal["stock", "etf", "crypto", "forex", "commodity", "index"]


def get_asset(s: Session, symbol: str) -> Asset:
    a = s.get(Asset, symbol)
    if a is None:
        raise HTTPException(404, "Actif inconnu")
    return a


def _views(s: Session, assets: list[Asset]) -> list[dict]:
    syms = [a.symbol for a in assets]
    quotes = {q.symbol: q for q in s.scalars(select(QuoteRow).where(QuoteRow.symbol.in_(syms)))}
    ans = latest_analyses(s, syms, light=True)
    favs = set(s.scalars(select(Favorite.symbol)))
    return [asset_view(a, quotes.get(a.symbol), ans.get(a.symbol), a.symbol in favs) for a in assets]


@router.get("/assets")
def assets(market: Market | None = None, favorites: bool = False, sort: Literal["score", "change", "loss", "turnover", "name"] = "turnover",
           limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=5000), s: Session = Depends(get_db)):
    q = select(Asset).where(Asset.active)
    if market:
        q = q.where(Asset.market == market)
    if favorites:
        q = q.where(Asset.symbol.in_(select(Favorite.symbol)))
    if sort in ("turnover", "name"):
        total = list(s.scalars(select(Asset.symbol).where(q.whereclause)))
        q = q.order_by(Asset.name if sort == "name" else Asset.turnover_eur.desc().nulls_last(), Asset.symbol)
        return {"items": _views(s, list(s.scalars(q.offset(offset).limit(limit)))), "total": len(total)}
    rows = _views(s, list(s.scalars(q)))
    if sort == "score":
        rows = sorted((r for r in rows if r["analysis"]), key=lambda r: -r["analysis"]["score"])
    else:
        rows = sorted((r for r in rows if r["quote"] and r["quote"]["change"] is not None), key=lambda r: r["quote"]["change"], reverse=sort == "change")
    return {"items": rows[offset:offset + limit], "total": len(rows)}


@router.get("/search")
def search(q: str = Query(min_length=1, max_length=40)):
    symbols, error = universe.search(get_market_data(), q.strip())
    with session_scope() as s:
        found = {a.symbol: a for a in s.scalars(select(Asset).where(Asset.symbol.in_(symbols)))}
        return {"items": _views(s, [found[x] for x in symbols if x in found]), "provider_error": error}


@router.get("/opportunities")
def get_opportunities(limit: int = Query(30, ge=1, le=100), s: Session = Depends(get_db)):
    rows = opportunities(s, limit)
    by = {a.symbol: a for a in s.scalars(select(Asset).where(Asset.symbol.in_([r.symbol for r in rows])))}
    return {"items": _views(s, [by[r.symbol] for r in rows if r.symbol in by])}


@router.get("/assets/{symbol}")
def asset(symbol: str):
    md = get_market_data()
    with session_scope() as s:
        a = get_asset(s, symbol)
        provider = a.provider
    error = None
    try:
        md.get_quote(symbol, provider, 20)
    except DataError as e:
        error = str(e)
    with session_scope() as s:
        a = get_asset(s, symbol)
        v = _views(s, [a])[0]
        an = latest_analyses(s, [symbol], 60).get(symbol)
        p = s.scalar(select(Position).where(Position.symbol == symbol))
        fx = None
        try:
            fx = md.fx_to_eur(a.currency)
        except DataError as e:
            error = error or str(e)
        from ..data import news
        return v | {"news": news.latest(s, symbol), "news_mood": news.mood(s, symbol), "full_analysis": analysis_view(an) if an else None, "provider_error": error, "fx": fx,
                    "position": {"qty": p.qty, "avg_price": p.avg_price, "managed_by": p.managed_by, "stop_loss": p.stop_loss, "take_profit": p.take_profit} if p else None,
                    "trades": [trade_view(t, a.name) for t in s.scalars(select(Trade).where(Trade.symbol == symbol).order_by(Trade.id.desc()).limit(50))]}


@router.get("/assets/{symbol}/quote")
def quote(symbol: str, s: Session = Depends(get_db)):
    a = get_asset(s, symbol)
    try:
        get_market_data().get_quote(symbol, a.provider, 15)
    except DataError as e:
        v = quote_view(symbol, s.get(QuoteRow, symbol))
        if v is None:
            raise HTTPException(503, str(e)) from e
        return v | {"error": str(e)}
    return quote_view(symbol, None)


@router.get("/assets/{symbol}/candles")
def candles(symbol: str, interval: Literal["15m", "1h", "4h", "1d"] = "1d", bars: int = Query(400, ge=50, le=1500), s: Session = Depends(get_db)):
    a = get_asset(s, symbol)
    try:
        df, provider = get_market_data().get_candles(symbol, interval, a.provider, bars + 200)
    except DataError as e:
        raise HTTPException(503, str(e)) from e
    if df.empty:
        raise HTTPException(503, "Le fournisseur n'a rendu aucune bougie pour cet intervalle")
    ma20, ma50, ma200 = (ind.sma(df["close"], n) for n in (20, 50, 200))
    r, (_, _, hist) = ind.rsi(df["close"]), ind.macd(df["close"])
    d = df.assign(ma20=ma20, ma50=ma50, ma200=ma200, rsi=r, macd=hist).tail(bars)
    clean = lambda x: None if x != x else float(f"{x:.8g}")  # noqa: E731
    return {"provider": provider, "interval": interval, "last_closed": d.index[-1].isoformat(),
            "columns": ["t", "open", "high", "low", "close", "volume", "ma20", "ma50", "ma200", "rsi", "macd"],
            "rows": [[int(t.timestamp()), *map(clean, v)] for t, v in zip(d.index, d[["open", "high", "low", "close", "volume", "ma20", "ma50", "ma200", "rsi", "macd"]].to_numpy())]}


@router.post("/assets/{symbol}/analyse")
def analyse_now(symbol: str):
    """Analyse immédiate à la demande, avec exactement la même logique que le moteur."""
    with session_scope() as s:
        a = get_asset(s, symbol)
        ctx = load_context(s, group_of(a.market))
    try:
        r = asset_result(get_market_data(), a, ctx)
    except DataError as e:
        raise HTTPException(503, str(e)) from e
    with session_scope() as s:
        store(s, r)
        s.get(Asset, symbol).last_analyzed_at = utcnow()
        s.flush()
        return analysis_view(latest_analyses(s, [symbol], 60)[symbol])


@router.put("/favorites/{symbol}")
def add_favorite(symbol: str, s: Session = Depends(get_db)):
    get_asset(s, symbol)
    if not s.get(Favorite, (current_uid(), symbol)):
        s.add(Favorite(symbol=symbol))
    return {"favorite": True}


@router.delete("/favorites/{symbol}")
def del_favorite(symbol: str, s: Session = Depends(get_db)):
    if f := s.get(Favorite, (current_uid(), symbol)):
        s.delete(f)
    return {"favorite": False}
