from __future__ import annotations

import csv
import io
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..abonnement import require
from ..brain.memory import remember
from ..data.service import get_market_data
from ..db import get_db, utcnow
from ..models import Asset, EquitySnapshot, Portfolio, Position, QuoteRow, Trade, User
from ..security import audit, current_user
from ..trading.broker import Broker, Order, OrderError
from ..trading.valuation import get_portfolio, valuate
from .views import quote_view, trade_view

router = APIRouter(prefix="/api", tags=["portefeuille"], dependencies=[Depends(current_user)])


@router.get("/portfolio")
def portfolio(s: Session = Depends(get_db)):
    pf = get_portfolio(s)
    md = get_market_data()
    live = {}
    rows = {q.symbol: q for q in s.scalars(select(QuoteRow).where(QuoteRow.symbol.in_(select(Position.symbol))))}
    for p in s.scalars(select(Position)):
        q = md.cached_quote(p.symbol)
        if q and q.as_of > p.last_price_at:
            live[p.symbol] = (q.price, p.last_fx)
    v = valuate(s, live)
    names = dict(s.execute(select(Asset.symbol, Asset.name).where(Asset.symbol.in_(select(Position.symbol)))).all())
    closed = [t for t in s.scalars(select(Trade).where(Trade.side == "sell"))]
    wins = [t for t in closed if (t.realized_pnl_eur or 0) > 0]
    gains, losses = sum(t.realized_pnl_eur for t in wins), -sum(t.realized_pnl_eur for t in closed if t.realized_pnl_eur < 0)
    by = lambda m: sum(t.realized_pnl_eur for t in closed if t.managed_by == m)  # noqa: E731
    return {
        "equity": v.equity, "cash": v.cash, "exposure": v.exposure, "unrealized": v.unrealized, "realized": pf.realized_pnl, "fees": pf.fees_paid,
        "initial": pf.initial_cash, "total_return": v.equity / pf.initial_cash - 1, "day_return": v.day_return, "day_change": v.equity - pf.day_start_equity,
        "drawdown": v.drawdown, "peak": pf.peak_equity, "since": pf.created_at.isoformat(),
        "stats": {"closed": len(closed), "win_rate": len(wins) / len(closed) if closed else None, "profit_factor": gains / losses if losses else None,
                  "realized_auto": by("auto"), "realized_manual": by("manual")},
        "positions": [{
            "symbol": i["position"].symbol, "name": names.get(i["position"].symbol, i["position"].symbol), "market": i["position"].market, "qty": i["position"].qty,
            "avg_price": i["position"].avg_price, "price": i["price"], "currency": i["position"].currency, "value": i["value"], "cost": i["position"].cost_eur, "pnl": i["pnl"],
            "pnl_pct": i["pnl_pct"], "weight": i["value"] / v.equity if v.equity else 0, "stop_loss": i["position"].stop_loss, "take_profit": i["position"].take_profit,
            "managed_by": i["position"].managed_by, "strategy": i["position"].strategy, "opened_at": i["position"].opened_at.isoformat(),
            "protected_until": i["position"].protected_until.isoformat(), "quote": quote_view(i["position"].symbol, rows.get(i["position"].symbol))} for i in v.items],
    }


@router.get("/portfolio/equity")
def equity(days: int = Query(30, ge=1, le=3650), s: Session = Depends(get_db)):
    rows = list(s.scalars(select(EquitySnapshot).where(EquitySnapshot.at > utcnow() - timedelta(days=days)).order_by(EquitySnapshot.at)))
    step = max(1, len(rows) // 500)
    return [{"t": int(r.at.timestamp()), "v": round(r.equity, 2), "dd": round(r.drawdown, 5)} for i, r in enumerate(rows) if i % step == 0 or i == len(rows) - 1]


class OrderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: str = Field(min_length=1, max_length=32)
    side: Literal["buy", "sell"]
    amount_eur: float | None = Field(None, gt=0, le=1_000_000, allow_inf_nan=False)
    fraction: float = Field(1.0, gt=0, le=1, allow_inf_nan=False)
    stop_loss: float | None = Field(None, gt=0, allow_inf_nan=False)
    take_profit: float | None = Field(None, gt=0, allow_inf_nan=False)
    order_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9-]+$")

    @model_validator(mode="after")
    def _amount(self):
        if self.side == "buy" and self.amount_eur is None:
            raise ValueError("Montant obligatoire pour un achat")
        return self

    def to_order(self) -> Order:
        return Order(self.symbol, self.side, f"manual:{self.order_id}", "manual", self.amount_eur, self.fraction, self.stop_loss, self.take_profit,
                     reason="Ordre passé depuis l'application")


def _fail(e: OrderError):
    raise HTTPException(422, {"message": str(e), "checks": e.checks}) from e


@router.post("/orders/preview")
def preview(body: OrderIn):
    try:
        return Broker(get_market_data()).preview(body.to_order())
    except OrderError as e:
        _fail(e)


@router.post("/orders")
def order(body: OrderIn, u: User = Depends(current_user), s: Session = Depends(get_db)):
    try:
        t = Broker(get_market_data()).execute(body.to_order())
    except OrderError as e:
        _fail(e)
    audit(s, u.email, f"ordre.{body.side}", {"symbol": body.symbol, "trade": t.id})
    a = s.get(Asset, t.symbol)
    return trade_view(t, a.name if a else "")


class Protection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stop_loss: float | None = Field(None, gt=0, allow_inf_nan=False)
    take_profit: float | None = Field(None, gt=0, allow_inf_nan=False)
    managed_by: Literal["manual", "auto"] | None = None


@router.put("/positions/{symbol}/protection")
def protection(symbol: str, body: Protection, u: User = Depends(current_user), s: Session = Depends(get_db)):
    try:
        Broker(get_market_data()).update_protection(symbol, body.stop_loss, body.take_profit, body.managed_by)
    except OrderError as e:
        _fail(e)
    audit(s, u.email, "position.protection", {"symbol": symbol, **body.model_dump()})
    return {"ok": True}


def _trades(s: Session, side, origin, symbol):
    q = select(Trade).order_by(Trade.executed_at.desc(), Trade.id.desc())
    if side:
        q = q.where(Trade.side == side)
    if origin:
        q = q.where(Trade.origin == origin)
    if symbol:
        q = q.where(Trade.symbol == symbol)
    return q


@router.get("/trades")
def trades(side: Literal["buy", "sell"] | None = None, origin: Literal["manual", "auto", "stop_loss", "take_profit"] | None = None,
           symbol: str | None = Query(None, max_length=32), limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0), s: Session = Depends(get_db)):
    q = _trades(s, side, origin, symbol)
    total = s.scalar(select(func.count()).select_from(q.subquery()))
    rows = list(s.scalars(q.limit(limit).offset(offset)))
    names = dict(s.execute(select(Asset.symbol, Asset.name).where(Asset.symbol.in_({t.symbol for t in rows}))).all())
    return {"items": [trade_view(t, names.get(t.symbol, "")) for t in rows], "total": total}


@router.get("/trades.csv")
def trades_csv(s: Session = Depends(get_db)):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    cols = ["executed_at", "symbol", "market", "side", "qty", "fill_price", "currency", "fx", "notional_eur", "fee_eur", "slippage_eur", "realized_pnl_eur", "origin",
            "strategy", "regime", "score", "quote_provider", "reason"]
    w.writerow(cols)
    for t in s.scalars(_trades(s, None, None, None)):
        row = [getattr(t, c) for c in cols]
        # Un texte commençant par = + - @ serait interprété comme une formule par un tableur.
        w.writerow(["'" + x if isinstance(x, str) and x[:1] in "=+-@" else x for x in row])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="nextrade-transactions.csv"'})


class Reset(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal["REMETTRE A ZERO"]
    initial_cash: float = Field(1000, ge=100, le=1_000_000, allow_inf_nan=False)


@router.post("/portfolio/reset")
def reset(body: Reset, u: User = Depends(current_user), s: Session = Depends(get_db)):
    """Ferme le portefeuille virtuel et repart du capital choisi. Les transactions restent dans l'historique."""
    if body.initial_cash != 1000:
        require(s, u, "capital")
    pf = get_portfolio(s)
    s.execute(delete(Position))
    s.execute(delete(EquitySnapshot))
    pf.initial_cash = pf.cash = pf.peak_equity = pf.day_start_equity = body.initial_cash
    pf.realized_pnl = pf.fees_paid = 0.0
    pf.day, pf.created_at, pf.version = utcnow().date().isoformat(), utcnow(), pf.version + 1
    pf.halted, pf.halt_reason, pf.halted_at = False, "", None
    audit(s, u.email, "portefeuille.remise_a_zero", {"initial": body.initial_cash})
    remember(s, "params", "Portefeuille virtuel remis à zéro", f"Nouveau capital : {body.initial_cash:.2f} €")
    return {"ok": True}
