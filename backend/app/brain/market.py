"""Market Intelligence : analyse un actif, explique son score, enregistre la prédiction correspondante."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..backtest.lab import np_safe
from ..data.base import INTERVAL_SECONDS, DataError
from ..data.service import analysis_interval, group_of
from ..db import utcnow
from ..models import Analysis, Asset, Prediction
from ..tenant import OWNER_ID, acting
from . import indicators as ind
from .models import HORIZON, active_model, model_matrix
from .strategies import STRATEGIES, positions
from .versions import active_versions, evidence, load_stats


@dataclass
class Context:
    """Éléments chargés une fois par cycle et par famille de marché."""

    grp: str
    params: dict[str, dict]
    version_ids: dict[str, int]
    stats: dict
    model_info: dict | None
    model: object | None
    min_score: float
    live: dict = field(default_factory=dict)  # expérience réelle, voir experience.py


def load_context(s: Session, grp: str, min_score: float | None = None) -> Context:
    from ..app_settings import load
    from .experience import live_stats
    if min_score is None:  # les analyses sont communes : leur avis suit le réglage du propriétaire
        with acting(OWNER_ID):
            min_score = load(s, "auto").min_score
    v = active_versions(s, grp)
    info, model = active_model(s, grp)
    return Context(grp, {k: {**STRATEGIES[k].defaults, **x.params} for k, x in v.items()}, {k: x.version for k, x in v.items()},
                   load_stats(s, grp), info if model is not None else None, model, min_score, live_stats(s, grp))


@dataclass
class Result:
    symbol: str
    market: str
    interval: str
    bar_ts: datetime
    price: float
    atr: float
    regime: str
    score: float
    verdict: str
    best: str
    proven: bool
    indicators: dict
    signals: list = field(default_factory=list)
    components: list = field(default_factory=list)
    ml: dict = field(default_factory=dict)

    @classmethod
    def from_row(cls, a: Analysis) -> "Result":
        """Reconstitue un résultat à partir de la mémoire, pour agir sur un signal trouvé lors d'un cycle précédent."""
        best = next((x for x in a.signals if x["strategy"] == a.best_strategy), {})
        return cls(a.symbol, a.market, a.interval, a.bar_ts, a.price, float(a.indicators.get("atr") or 0), a.regime, a.score, a.verdict, a.best_strategy,
                   bool(best.get("enough")), a.indicators, a.signals, a.components, a.ml)

    def buyable(self, min_score: float) -> bool:
        """Un achat est permis : signal récent d'une stratégie non perdante, score suffisant, modèle non défavorable."""
        best = next((x for x in self.signals if x["strategy"] == self.best), None)
        ml_ok = self.ml.get("status") != "active" or self.ml["prob"] >= self.ml["base_rate"]
        # « watch » signifie déjà : stratégie non perdante et volatilité normale.
        return bool(best and best["fresh"] and self.verdict in ("buy", "watch") and self.score >= min_score and ml_ok and self.atr > 0)

    @property
    def targets(self) -> dict[str, bool]:
        return {x["strategy"]: x["invested"] for x in self.signals}


def max_bar_age(market: str) -> float:
    """Âge maximal (secondes) depuis l'OUVERTURE de la dernière bougie terminée. Couvre week-ends et jours fériés."""
    return 2.5 * INTERVAL_SECONDS["4h"] if market == "crypto" else 6 * 86400


def analyse(symbol: str, market: str, tradable: bool, df: pd.DataFrame, ctx: Context) -> Result:
    if len(df) < 220:
        raise DataError(f"Historique insuffisant ({len(df)} bougies, 220 nécessaires)")
    bar = df.index[-1].to_pydatetime()
    if (utcnow() - bar).total_seconds() > max_bar_age(market):
        raise DataError(f"Dernière bougie trop ancienne ({bar:%d/%m/%Y %H:%M} UTC)")
    f = ind.features(df)
    last = f.iloc[-1]
    reg, price, atr = str(last["regime"]), float(last["close"]), float(last["atr"])
    if not math.isfinite(atr) or atr <= 0:
        raise DataError("Volatilité nulle ou incalculable : cours figés")
    if market == "crypto" and atr / price < 0.0015:
        raise DataError("Cours figés : jeton indexé sur une monnaie")

    from .experience import live_for
    signals = []
    for key, params in ctx.params.items():
        pos = positions(key, df, params, f)
        invested = bool(pos[-1])
        age = int(len(pos) - 1 - np.flatnonzero(pos == 0)[-1]) if invested and (pos == 0).any() else (len(pos) if invested else 0)
        ev = evidence(ctx.stats, key, reg)
        lv = live_for(ctx.live, key, reg)
        signals.append({"strategy": key, "name": STRATEGIES[key].name, "invested": invested, "fresh": invested and age <= 2,
                        "age": age, "quality": round(ev.quality, 3),
                        "live": {"n": lv.n, "days": lv.days, "mean": round(lv.mean, 5), "adj": round(lv.adj, 4), "paused": lv.paused} if lv else None,
                        "trades": ev.trades, "expectancy": ev.expectancy,
                        "enough": ev.enough, "version": ctx.version_ids[key]})

    ml: dict = {"status": "none"}
    if ctx.model is not None:
        prob = float(ctx.model.predict_proba(model_matrix(f.tail(1)))[0, 1])
        ml = {"status": "active", "prob": round(prob, 4), "base_rate": ctx.model_info["base_rate"], "version": ctx.model_info["version"],
              "algo": ctx.model_info["algo"], "model_id": ctx.model_info["id"], "horizon": ctx.model_info["horizon"]}

    live = [x for x in signals if x["invested"]]
    best = max(live, key=lambda x: (x["fresh"], x["quality"] + ((x["live"] or {}).get("adj") or 0)), default=None)
    comps = []
    if best:
        pts = 45 * best["quality"] * (1 if best["fresh"] else 0.5)
        proof = (f"{best['trades']} trades hors échantillon, {best['expectancy'] * 100:+.2f} % net en moyenne".replace(".", ",")
                 if best["trades"] else "aucune mesure hors échantillon pour l'instant")
        comps.append(("Meilleure stratégie", pts, 45, f"{best['name']} : signal {'récent' if best['fresh'] else 'déjà ancien'} ; {proof}"))
    else:
        comps.append(("Meilleure stratégie", 0, 45, "Aucune stratégie n'est à l'achat"))
    lv = best and best["live"]
    if lv:
        comps.append(("Expérience réelle", 45 * lv["adj"], 0, f"{lv['n']} signaux déjà suivis, {lv['mean'] * 100:+.1f} % en moyenne".replace(".", ",")
                      + (" : stratégie mise en pause" if lv["paused"] else "")))
    comps.append(("Accord entre stratégies", 10 * min(1, max(0, len(live) - 1) / 2), 10, f"{len(live)} sur {len(signals)} à l'achat"))
    trend = (0.4 * (price > last["sma50"]) + 0.3 * bool(last["sma50"] > last["sma200"]) + 0.3 * bool(last["roc20"] > 0)) if pd.notna(last["sma200"]) else 0
    comps.append(("Tendance", 15 * trend, 15, ind.REGIMES[reg]))
    vr = last["volume_ratio"]
    comps.append(("Volume", 5.0 if pd.isna(vr) else 10 * float(np.clip((vr - 0.6) / 1.4, 0, 1)), 10,
                  "Non publié pour cet actif" if pd.isna(vr) else f"{vr:.1f} fois la moyenne des 20 dernières bougies".replace(".", ",")))
    if ml["status"] == "active":
        edge = ml["prob"] - ml["base_rate"]
        comps.append(("Modèle prédictif", 20 * float(np.clip(0.5 + edge / 0.2, 0, 1)), 20,
                      f"Probabilité de hausse {ml['prob'] * 100:.0f} % contre {ml['base_rate'] * 100:.0f} % en temps normal"))
    else:
        comps.append(("Modèle prédictif", 10, 20, "Aucun modèle n'a encore passé la validation : avis neutre"))
    penalty = {"stress": -15, "bear": -8}.get(reg, 0)
    if penalty:
        comps.append(("Régime défavorable", penalty, 0, ind.REGIMES[reg]))
    score = float(np.clip(sum(c[1] for c in comps), 0, 100))

    ok_ml = ml["status"] != "active" or ml["prob"] >= ml["base_rate"]
    verdict = "avoid"
    if best and best["quality"] >= 0.5 and not (lv and lv["paused"]) and reg != "stress":
        verdict = "buy" if tradable and best["fresh"] and ok_ml and score >= ctx.min_score else "watch"

    sup, res = ind.support_resistance(df)
    keys = ["rsi", "macd", "macd_signal", "macd_hist", "sma20", "sma50", "sma200", "atr", "atr_pct", "vol_rank", "adx", "volume_ratio",
            "roc5", "roc20", "roc60", "zscore20", "drawdown60"]
    indicators = {k: float(last[k]) if pd.notna(last[k]) else None for k in keys}
    indicators |= {"support": sup, "resistance": res, "regime_changes": ind.regime_changes(f["regime"])}
    return Result(symbol, market, analysis_interval(market), bar, price, atr, reg, round(score, 1), verdict, best["strategy"] if best else "",
                  bool(best and best["enough"]), np_safe(indicators), np_safe(signals),
                  [{"label": a, "points": round(float(b), 1), "max": c, "detail": d} for a, b, c, d in comps], ml)


def store(s: Session, r: Result) -> bool:
    """Enregistre l'analyse et les prédictions associées. Une seule par bougie, même après un redémarrage."""
    row = s.scalar(select(Analysis).where(Analysis.symbol == r.symbol, Analysis.bar_ts == r.bar_ts))
    values = dict(market=r.market, interval=r.interval, price=r.price, regime=r.regime, score=r.score, verdict=r.verdict, best_strategy=r.best,
                  indicators=r.indicators, signals=r.signals, components=r.components, ml=r.ml)
    if row:
        for k, v in values.items():
            setattr(row, k, v)
        return False
    s.add(Analysis(symbol=r.symbol, bar_ts=r.bar_ts, **values))
    grp = group_of(r.market)
    common = dict(symbol=r.symbol, grp=grp, bar_ts=r.bar_ts, interval=r.interval, entry_price=r.price)
    if r.verdict == "buy":  # l'avis global n'est une prédiction de hausse que lorsqu'il recommande l'achat
        s.add(Prediction(source="ensemble", horizon=HORIZON[grp], predicted_up=True, **common))
    for x in r.signals:
        # Tout nouveau signal est suivi, même refusé ou issu d'une stratégie en pause : c'est ce qui permet de lui redonner sa chance.
        if x["invested"] and x["age"] == 1:
            s.add(Prediction(source=f"signal:{x['strategy']}:{r.regime}"[:40], horizon=HORIZON[grp], predicted_up=True, **common))
    if r.ml.get("status") == "active":
        s.add(Prediction(source=f"model:{r.ml['model_id']}", model_id=r.ml["model_id"], horizon=r.ml["horizon"],
                         predicted_up=r.ml["prob"] >= r.ml["base_rate"], prob=r.ml["prob"], base_rate=r.ml["base_rate"], **common))
    return True


def latest_analyses(s: Session, symbols: list[str] | None = None, max_days: int = 7, light: bool = False):
    """Dernière analyse de chaque actif. `light` : sans les détails, pour les listes."""
    from datetime import timedelta

    from sqlalchemy import func
    from sqlalchemy.orm import defer
    sub = select(func.max(Analysis.id)).where(Analysis.created_at > utcnow() - timedelta(days=max_days))
    if symbols is not None:
        sub = sub.where(Analysis.symbol.in_(symbols))
    q = select(Analysis).where(Analysis.id.in_(sub.group_by(Analysis.symbol)))
    if light:
        q = q.options(*(defer(c) for c in (Analysis.indicators, Analysis.signals, Analysis.components, Analysis.ml)))
    return {a.symbol: a for a in s.scalars(q)}


def asset_result(md, a: Asset, ctx: Context) -> Result:
    df, _ = md.get_candles(a.symbol, analysis_interval(a.market), a.provider, 520)
    return analyse(a.symbol, a.market, a.tradable, df, ctx)
