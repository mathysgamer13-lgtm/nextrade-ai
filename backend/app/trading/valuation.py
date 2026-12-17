"""Valorisation du portefeuille en euros."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import utcnow
from ..models import Portfolio, Position
from ..tenant import current_uid


def get_portfolio(s: Session) -> Portfolio:
    """Portefeuille du compte en cours, créé au premier accès."""
    uid = current_uid()
    p = s.get(Portfolio, uid)
    if p is None:
        p = Portfolio(id=uid, day=utcnow().date().isoformat())
        s.add(p)
        s.flush()
    return p


def position_value(p: Position, price: float, fx: float) -> float:
    """Valeur en euros.

    Une position de change n'est pas un stock de devises : acheter EUR/USD avec des euros laisserait sinon un gain
    toujours nul. Elle est traitée comme un contrat sans levier : montant investi + variation du cours convertie.
    """
    if p.market == "forex":
        return max(0.0, p.notional_eur + p.qty * (price - p.avg_price) * fx)
    return p.qty * price * fx


@dataclass
class Valuation:
    equity: float
    cash: float
    exposure: float
    unrealized: float
    drawdown: float
    day_return: float
    items: list[dict]


def valuate(s: Session, live: dict[str, tuple[float, float]] | None = None) -> Valuation:
    """`live` : prix et taux de change plus récents que ceux enregistrés."""
    pf = get_portfolio(s)
    items, total = [], 0.0
    for p in s.scalars(select(Position).order_by(Position.opened_at)):
        price, fx = (live or {}).get(p.symbol, (p.last_price, p.last_fx))
        v = position_value(p, price, fx)
        total += v
        items.append({"position": p, "price": price, "fx": fx, "value": v, "pnl": v - p.cost_eur, "pnl_pct": v / p.cost_eur - 1 if p.cost_eur else 0})
    eq = pf.cash + total
    return Valuation(eq, pf.cash, total, sum(i["pnl"] for i in items), eq / max(pf.peak_equity, 1e-9) - 1, eq / max(pf.day_start_equity, 1e-9) - 1, items)
