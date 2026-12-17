"""Tout ce que fait l'IA : fil unique, leçons et expérience."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..brain import experience
from ..brain.strategies import STRATEGIES
from ..db import get_db, utcnow
from ..models import Analysis, Asset, Decision, Lesson, MemoryEvent, Trade
from ..security import current_user

router = APIRouter(prefix="/api", tags=["activité"], dependencies=[Depends(current_user)])
Filter = Literal["all", "decisions", "analyses", "lessons"]
VERB = {("buy", "executed"): "Achat", ("sell", "executed"): "Vente", ("buy", "rejected"): "Achat refusé", ("sell", "rejected"): "Vente refusée", ("buy", "skipped"): "Pas d'achat"}


@router.get("/activity")
def activity(kind: Filter = "all", before: datetime | None = None, limit: int = Query(50, ge=1, le=100), s: Session = Depends(get_db)):
    """Analyses, décisions, leçons et mémoire, du plus récent au plus ancien. `before` : date du dernier élément reçu."""
    at = before if before is None or before.tzinfo else before.replace(tzinfo=timezone.utc)
    at = at or utcnow()
    out: list[dict] = []

    def add(when, id_, k, title, detail="", symbol="", **data):
        out.append({"id": id_, "kind": k, "at": when.isoformat(), "title": title, "detail": detail, "symbol": symbol, "data": data})

    if kind in ("all", "decisions"):
        q = select(Decision, Asset.name, Trade.realized_pnl_eur, Trade.realized_pct).join(Asset, Asset.symbol == Decision.symbol, isouter=True).join(
            Trade, Trade.id == Decision.trade_id, isouter=True).where(Decision.at < at).order_by(Decision.at.desc()).limit(limit)
        for d, name, pnl, pct in s.execute(q):
            add(d.at, f"d{d.id}", d.side if d.outcome == "executed" else d.outcome, f"{VERB.get((d.side, d.outcome), 'Décision')} : {name or d.symbol}", d.reason, d.symbol,
                origin=d.origin, amount=d.amount_eur, score=d.score, pnl=pnl, pct=pct, strategy=STRATEGIES[d.strategy].name if d.strategy in STRATEGIES else "",
                checks=[c for c in d.checks if not c.get("ok")] if d.outcome == "rejected" else [], passed=sum(bool(c.get("ok")) for c in d.checks))
    if kind in ("all", "analyses"):
        cols = (Analysis.id, Analysis.created_at, Analysis.symbol, Analysis.score, Analysis.verdict, Analysis.regime, Analysis.market, Analysis.price, Analysis.best_strategy)
        for i, when, sym, score, verdict, regime, market, price, best, name in s.execute(select(*cols, Asset.name).join(Asset, Asset.symbol == Analysis.symbol).where(
                Analysis.created_at < at).order_by(Analysis.created_at.desc()).limit(limit)):
            add(when, f"a{i}", "analysis", name, STRATEGIES[best].name + " à l'achat" if best in STRATEGIES else "Aucune stratégie à l'achat", sym, score=score, verdict=verdict,
                regime=regime, market=market, price=price)
    if kind in ("all", "lessons"):
        for x in s.scalars(select(Lesson).where(Lesson.at < at).order_by(Lesson.at.desc()).limit(limit)):
            add(x.at, f"l{x.id}", "lesson", x.title, x.action, x.symbol, won=x.won, pnl=x.pnl_eur, pct=x.ret)
        for m in s.scalars(select(MemoryEvent).where(MemoryEvent.at < at, MemoryEvent.kind.in_(("learning",) if kind == "lessons" else ("learning", "params", "incident", "error"))).order_by(
                MemoryEvent.at.desc()).limit(limit)):
            add(m.at, f"m{m.id}", m.kind, m.title, "" if m.kind == "error" and m.title.startswith("Erreur") else m.detail, m.symbol)
    out.sort(key=lambda x: x["at"], reverse=True)
    return {"items": out[:limit], "more": len(out) > limit}


@router.get("/lessons")
def lessons(limit: int = Query(30, ge=1, le=100), s: Session = Depends(get_db)):
    tags = [{"tag": t, "label": experience.CAUSES.get(t, t), "won": w, "count": n, "pnl": pnl} for t, w, n, pnl in s.execute(
        select(Lesson.tag, Lesson.won, func.count(), func.sum(Lesson.pnl_eur)).group_by(Lesson.tag, Lesson.won).order_by(func.count().desc()))]
    rows = list(s.scalars(select(Lesson).order_by(Lesson.at.desc()).limit(limit)))
    cols = ("id", "symbol", "market", "strategy", "regime", "won", "pnl_eur", "ret", "best", "worst", "hours", "tag", "title", "detail", "action", "after")
    return {"experience": experience.overview(s), "causes": tags, "items": [{c: getattr(x, c) for c in cols} | {"at": x.at.isoformat(), "pending": x.review_at is not None,
                                                                                                                "strategy_name": STRATEGIES[x.strategy].name} for x in rows]}
