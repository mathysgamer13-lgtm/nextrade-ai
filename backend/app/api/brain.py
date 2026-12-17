from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..app_settings import load
from ..backtest.lab import np_safe, run_lab
from ..brain import indicators as ind
from ..brain.memory import remember
from ..brain.strategies import STRATEGIES, validate_params
from ..brain.versions import GROUPS, activate, active_versions, evidence, load_stats
from ..data.base import DataError
from ..data.service import analysis_interval, get_market_data, group_of
from ..db import get_db, session_scope
from ..models import Analysis, Asset, Backtest, Decision, MemoryEvent, ModelVersion, Prediction, ScheduledJob, StrategyVersion, Trade, User
from ..security import audit, current_user, owner_only

router = APIRouter(prefix="/api", tags=["nextrade brain"], dependencies=[Depends(current_user)])
iso = lambda d: d.isoformat() if d else None  # noqa: E731


def _prediction_stats(s: Session, where) -> dict:
    rows = s.execute(select(Prediction.predicted_up, Prediction.outcome_up, Prediction.prob, Prediction.base_rate, Prediction.outcome_return).where(
        Prediction.resolved_at.is_not(None), where)).all()
    waiting = s.scalar(select(func.count()).select_from(Prediction).where(Prediction.resolved_at.is_(None), where)) or 0
    n = len(rows)
    out = {"resolved": n, "waiting": waiting, "accuracy": None, "average_return": None, "brier": None, "brier_reference": None}
    if n:
        out["accuracy"] = sum(r[0] == r[1] for r in rows) / n
        out["average_return"] = sum(r[4] for r in rows) / n
        p = [r for r in rows if r[2] is not None]
        if p:
            out["brier"] = sum((r[2] - r[1]) ** 2 for r in p) / len(p)
            out["brier_reference"] = sum((r[3] - r[1]) ** 2 for r in p) / len(p)
    return out


def model_view(m) -> dict:
    return {"id": m.id, "grp": m.grp, "group_name": GROUPS[m.grp], "version": m.version, "algo": m.algo, "status": m.status, "note": m.note, "metrics": m.metrics,
            "base_rate": m.base_rate, "horizon": m.horizon, "train_start": iso(m.train_start), "train_end": iso(m.train_end), "created_at": iso(m.created_at),
            "activated_at": iso(m.activated_at)}


MODEL_COLS = [c for c in ModelVersion.__table__.columns if c.name != "blob"]  # le binaire n'a pas à voyager


@router.get("/brain")
def overview(s: Session = Depends(get_db)):
    models = s.execute(select(*MODEL_COLS).order_by(ModelVersion.id.desc()).limit(20)).all()
    job = s.get(ScheduledJob, "learning")
    regimes = {}
    for m, r, n in s.execute(select(Analysis.market, Analysis.regime, func.count()).where(Analysis.id.in_(select(func.max(Analysis.id)).group_by(Analysis.symbol))).group_by(
            Analysis.market, Analysis.regime)):
        regimes.setdefault(m, {})[r] = n
    return {"models": [model_view(m) for m in models], "regimes": regimes, "regime_names": ind.REGIMES,
            "predictions": {"ensemble": _prediction_stats(s, Prediction.source == "ensemble"), "model": _prediction_stats(s, Prediction.model_id.is_not(None))},
            "learning": {"last_run": iso(job.last_run_at) if job else None, "status": job.last_status if job else None},
            "counts": {"analyses": s.scalar(select(func.count()).select_from(Analysis)), "decisions": s.scalar(select(func.count()).select_from(Decision)),
                       "assets": s.scalar(select(func.count()).select_from(Asset).where(Asset.active))}}


@router.get("/brain/memory")
def memory(kind: Literal["learning", "params", "trade", "error", "incident"] | None = None, before: int | None = None, limit: int = Query(40, ge=1, le=200),
           s: Session = Depends(get_db)):
    q = select(MemoryEvent).order_by(MemoryEvent.id.desc())
    if kind:
        q = q.where(MemoryEvent.kind == kind)
    if before:
        q = q.where(MemoryEvent.id < before)
    return [{"id": m.id, "at": iso(m.at), "kind": m.kind, "title": m.title, "detail": m.detail, "symbol": m.symbol, "data": m.data} for m in s.scalars(q.limit(limit))]


@router.get("/brain/analyses")
def analyses(limit: int = Query(40, ge=1, le=200), before: int | None = None, s: Session = Depends(get_db)):
    q = select(Analysis, Asset.name).join(Asset, Asset.symbol == Analysis.symbol).order_by(Analysis.id.desc())
    if before:
        q = q.where(Analysis.id < before)
    return [{"id": a.id, "at": iso(a.created_at), "symbol": a.symbol, "name": n, "score": a.score, "verdict": a.verdict, "regime": a.regime, "strategy": a.best_strategy}
            for a, n in s.execute(q.limit(limit))]


@router.get("/brain/decisions")
def decisions(outcome: Literal["executed", "rejected", "skipped"] | None = None, before: int | None = None, limit: int = Query(40, ge=1, le=200), s: Session = Depends(get_db)):
    q = select(Decision, Asset.name, Trade.realized_pnl_eur).join(Asset, Asset.symbol == Decision.symbol, isouter=True).join(
        Trade, Trade.id == Decision.trade_id, isouter=True).order_by(Decision.id.desc())
    if outcome:
        q = q.where(Decision.outcome == outcome)
    if before:
        q = q.where(Decision.id < before)
    return [{"id": d.id, "at": iso(d.at), "symbol": d.symbol, "name": n or d.symbol, "side": d.side, "origin": d.origin, "outcome": d.outcome, "amount_eur": d.amount_eur,
             "reason": d.reason, "checks": d.checks, "strategy": d.strategy, "score": d.score, "pnl": pnl} for d, n, pnl in s.execute(q.limit(limit))]


@router.get("/brain/predictions")
def predictions(limit: int = Query(40, ge=1, le=200), s: Session = Depends(get_db)):
    q = select(Prediction, Asset.name).join(Asset, Asset.symbol == Prediction.symbol).where(~Prediction.source.startswith("signal:")).order_by(
        Prediction.resolved_at.desc().nulls_last(), Prediction.id.desc()).limit(limit)
    return [{"id": p.id, "symbol": p.symbol, "name": n, "source": p.source, "at": iso(p.bar_ts), "horizon": p.horizon, "interval": p.interval, "predicted_up": p.predicted_up,
             "prob": p.prob, "base_rate": p.base_rate, "resolved_at": iso(p.resolved_at), "outcome_up": p.outcome_up, "outcome_return": p.outcome_return} for p, n in s.execute(q)]


@router.get("/brain/markets")
def by_market(s: Session = Depends(get_db)):
    """Performance réelle par marché et par stratégie, à partir des ventes."""
    def agg(col):
        return [{"key": k, "trades": n, "pnl": pnl, "wins": w} for k, n, pnl, w in s.execute(
            select(col, func.count(), func.sum(Trade.realized_pnl_eur), func.sum(func.cast(Trade.realized_pnl_eur > 0, Trade.id.type))).where(Trade.side == "sell").group_by(col))]
    return {"market": agg(Trade.market), "strategy": agg(Trade.strategy), "regime": agg(Trade.regime)}


# --- Stratégies ----------------------------------------------------------------
@router.get("/strategies")
def strategies(s: Session = Depends(get_db)):
    out = []
    live = {}
    for st, n, pnl, w in s.execute(select(Trade.strategy, func.count(), func.sum(Trade.realized_pnl_eur), func.sum(func.cast(Trade.realized_pnl_eur > 0, Trade.id.type))).where(
            Trade.side == "sell", Trade.strategy != "").group_by(Trade.strategy)):
        live[st] = {"trades": n, "pnl": pnl, "win_rate": w / n}
    acts = {g: active_versions(s, g) for g in GROUPS}
    stats = {g: load_stats(s, g) for g in GROUPS}
    for key, st in STRATEGIES.items():
        groups = []
        for g, gname in GROUPS.items():
            v = acts[g][key]
            rows = [{"regime": r, "regime_name": ind.REGIMES.get(r, "Tous régimes"), "trades": x.trades, "expectancy": x.expectancy, "t_stat": x.t_stat, "win_rate": x.win_rate,
                     "profit_factor": x.profit_factor, "max_drawdown": x.max_drawdown, "excess": x.excess, "excess_t": x.excess_t, "period_start": iso(x.period_start), "period_end": iso(x.period_end)}
                    for (k, r), x in sorted(stats[g].items()) if k == key]
            groups.append({"grp": g, "name": gname, "version": v.version, "params": {**st.defaults, **v.params}, "activated_at": iso(v.activated_at), "note": v.note,
                           "quality": evidence(stats[g], key, "all").quality, "stats": rows})
        out.append({"key": key, "name": st.name, "description": st.description, "defaults": st.defaults, "bounds": st.bounds, "groups": groups, "live": live.get(key)})
    return out


@router.get("/strategies/{key}/versions")
def versions(key: str, s: Session = Depends(get_db)):
    if key not in STRATEGIES:
        raise HTTPException(404, "Stratégie inconnue")
    return [{"id": v.id, "grp": v.grp, "group_name": GROUPS[v.grp], "version": v.version, "params": v.params, "status": v.status, "metrics": v.metrics, "note": v.note,
             "created_at": iso(v.created_at), "activated_at": iso(v.activated_at)} for v in s.scalars(select(StrategyVersion).where(StrategyVersion.strategy == key).order_by(
                 StrategyVersion.id.desc()).limit(60))]


@router.post("/strategies/versions/{vid}/activate")
def rollback(vid: int, s: Session = Depends(get_db), u: User = Depends(owner_only)):
    v = s.get(StrategyVersion, vid)
    if v is None:
        raise HTTPException(404, "Version introuvable")
    if v.status != "retired":  # une version refusée par la validation ne peut pas être forcée
        raise HTTPException(409, "Seule une version ayant déjà été validée puis remplacée peut être réactivée")
    activate(s, v, f"Retour demandé par {u.email}")
    audit(s, u.email, "strategie.retour", {"version": vid})
    return {"ok": True}


# --- Backtest ------------------------------------------------------------------
class LabItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strategy: str = Field(max_length=20)
    params: dict[str, float] = {}


class LabIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: str = Field(max_length=32)
    interval: Literal["1h", "4h", "1d"] | None = None
    start: datetime | None = None
    end: datetime | None = None
    capital: float = Field(1000, ge=100, le=1_000_000, allow_inf_nan=False)
    items: list[LabItem] = Field(min_length=1, max_length=5)


@router.post("/backtests")
def backtest(body: LabIn, u: User = Depends(current_user)):
    from ..abonnement import require
    with session_scope() as s:
        require(s, u, "backtest")
    from datetime import timezone
    with session_scope() as s:
        a = s.get(Asset, body.symbol)
        if a is None:
            raise HTTPException(404, "Actif inconnu")
        fees = load(s, "fees").get(a.market)
    try:
        items = [{"strategy": i.strategy, "params": validate_params(i.strategy, i.params)} for i in body.items if i.strategy in STRATEGIES]
        if len(items) != len(body.items):
            raise ValueError("Stratégie inconnue")
        utc = lambda d: d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)  # noqa: E731
        interval = body.interval or analysis_interval(a.market)
        df, provider = get_market_data().get_candles(a.symbol, interval, a.provider, 2200)
        out = run_lab(df, items, fees, utc(body.start), utc(body.end), body.capital)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except DataError as e:
        raise HTTPException(503, str(e)) from e
    out |= {"symbol": a.symbol, "name": a.name, "provider": provider, "interval": interval, "fees": fees.model_dump()}
    out = np_safe(out)
    with session_scope() as s:
        s.add(Backtest(symbol=a.symbol, request=body.model_dump(mode="json"),
                       summary={"results": [{"name": r["name"], "metrics": r["metrics"]} for r in out["results"]], "benchmark": out["benchmark"]["metrics"], "interval": interval}))
    return out


@router.get("/backtests")
def backtests(limit: int = Query(20, ge=1, le=100), s: Session = Depends(get_db)):
    return [{"id": b.id, "at": iso(b.created_at), "symbol": b.symbol, "request": b.request, "summary": b.summary} for b in s.scalars(select(Backtest).order_by(
        Backtest.id.desc()).limit(limit))]
