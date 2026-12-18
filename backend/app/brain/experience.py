"""L'expérience : ce que les signaux ont réellement donné, et ce que l'IA en retient.

Trois sources de leçons, dans l'ordre de ce qu'elles pèsent :
- chaque vente de l'IA reçoit un bilan, gain ou perte, avec sa cause la plus probable ;
- chaque nouveau signal d'achat est suivi même s'il n'a pas été acheté : l'IA apprend ainsi bien plus vite que par ses seuls achats ;
- quelques jours après une vente, un second regard dit si elle était trop tôt, trop tard ou juste.

Trois conséquences, toutes bornées : la confiance accordée à une stratégie (donc le score et le montant), la mise en pause d'une
stratégie qui perd nettement, et une pause sur l'actif qui vient de faire perdre. Les réglages des stratégies, eux, ne changent jamais
ici : une cause répétée devient une hypothèse, que la séance hebdomadaire teste sur l'historique avant toute adoption.
"""
from __future__ import annotations

import logging
import math
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta

import pandas as pd
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..data.base import DataError
from ..data.service import MarketData, analysis_interval, group_of
from ..db import session_scope, utcnow
from ..events import emit
from ..models import Asset, Experience, Lesson, Trade
from ..tenant import EVERYONE, acting
from . import indicators as ind
from .models import HORIZON
from .strategies import _STOPS, STRATEGIES
from .versions import GROUPS, active_versions

log = logging.getLogger("nextrade.experience")
WINDOW = timedelta(days=180)
PRIOR_SD, PRIOR_N = {"crypto": 0.05, "classic": 0.04}, 4  # dispersion supposée avant d'avoir assez de mesures
PAUSE_DAYS, PAUSE_T = 8, -1.64
SECOND_LOOK = {"crypto": timedelta(days=2), "classic": timedelta(days=10)}

CAUSES = {
    "objectif": "Objectif atteint",
    "tendance_suivie": "Mouvement bien suivi",
    "gain_rendu": "Gagnant, mais une grande partie du gain a été rendue",
    "faux_signal": "Faux signal, le cours n'est jamais vraiment monté",
    "gain_perdu": "Position d'abord gagnante, finie en perte",
    "perte_limitee": "Signal éteint, perte coupée avant le stop",
    "frais": "Mouvement trop faible pour couvrir les frais",
}


# --- Confiance tirée de l'expérience --------------------------------------------
@dataclass(frozen=True)
class Live:
    n: int  # signaux
    days: int  # journées distinctes : dix signaux du même jour ne sont pas dix preuves
    mean: float
    wins: float
    t: float
    adj: float  # ajouté à la qualité de la stratégie, entre -0,2 et +0,2
    paused: bool


def measure(rows: list[tuple[datetime, float]], grp: str) -> Live | None:
    if not rows:
        return None
    by_day: dict = defaultdict(list)
    for at, r in rows:
        by_day[at.date()].append(r)
    d = [sum(v) / len(v) for v in by_day.values()]
    n, m = len(d), sum(d) / len(d)
    # Dispersion mélangée à une valeur prudente : sans cela, deux petits gains identiques passeraient pour une certitude.
    var = (sum((x - m) ** 2 for x in d) + PRIOR_N * PRIOR_SD[grp] ** 2) / (n - 1 + PRIOR_N)
    t = m / math.sqrt(var / n)
    return Live(len(rows), n, sum(r for _, r in rows) / len(rows), sum(r > 0 for _, r in rows) / len(rows), t, 0.2 * math.tanh(t / 2) * n / (n + 8),
                n >= PAUSE_DAYS and t < PAUSE_T)


def live_stats(s: Session, grp: str) -> dict[tuple[str, str], Live]:
    """Par stratégie et régime ; « all » pour tous les régimes confondus."""
    rows: dict[tuple[str, str], list] = defaultdict(list)
    for st, reg, at, ret in s.execute(select(Experience.strategy, Experience.regime, Experience.bar_ts, Experience.ret).where(
            Experience.grp == grp, Experience.bar_ts > utcnow() - WINDOW)):
        rows[(st, "all")].append((at, ret))
        rows[(st, reg)].append((at, ret))
    return {k: m for k, v in rows.items() if (m := measure(v, grp))}


def live_for(stats: dict[tuple[str, str], Live], strategy: str, regime: str) -> Live | None:
    """Le régime actuel s'il a été assez observé, sinon l'ensemble."""
    x = stats.get((strategy, regime))
    return x if x and x.days >= 5 else stats.get((strategy, "all"))


def size_factor(signal: dict) -> float:
    """Multiplie le montant : de 0,5 (l'expérience est mauvaise) à 1,5 (elle est bonne)."""
    return min(1.5, max(0.5, 1 + 2.5 * ((signal.get("live") or {}).get("adj") or 0)))


def record(s: Session, *, symbol: str, market: str, strategy: str, regime: str, bar_ts: datetime, ret: float, source: str) -> None:
    """Un signal compte une seule fois. Le résultat d'un achat réellement tenu remplace celui du simple suivi."""
    row = s.scalar(select(Experience).where(Experience.symbol == symbol, Experience.strategy == strategy, Experience.bar_ts == bar_ts))
    if row is None:
        s.add(Experience(symbol=symbol, market=market, grp=group_of(market), strategy=strategy, regime=regime, bar_ts=bar_ts, ret=ret, source=source))
    elif source == "trade" and row.source == "signal":
        row.ret, row.source, row.at = ret, source, utcnow()


# --- Pause sur un actif qui fait perdre --------------------------------------------
def resting(s: Session, symbol: str, market: str) -> tuple[datetime, int] | None:
    """Jusqu'à quand l'actif est laissé de côté, et nombre de pertes de suite. La durée double à chaque nouvelle perte.
    Les ventes de tous les comptes comptent : une erreur faite pour l'un sert de leçon à tous. Une même vente faite par plusieurs comptes ne compte qu'une fois."""
    losses, last, seen = 0, None, set()
    with acting(EVERYONE):
        rows = list(s.execute(select(Lesson.won, Lesson.at, Lesson.entry_price).where(Lesson.symbol == symbol).order_by(Lesson.at.desc()).limit(30)))
    for won, at, entry in rows:
        key = (round(entry or 0, 8), at.replace(minute=0, second=0, microsecond=0))
        if key in seen:
            continue
        seen.add(key)
        if len(seen) > 6:
            break
        if won:
            break
        losses, last = losses + 1, last or at
    if not losses:
        return None
    until = last + min(timedelta(days=30), timedelta(days=1 if market == "crypto" else 3) * 2 ** (losses - 1))
    return (until, losses) if until > utcnow() else None


# --- Bilan d'une vente -------------------------------------------------------------
def _pc(x: float) -> str:
    return f"{x * 100:+.1f} %".replace(".", ",")


def diagnose(origin: str, ret: float, best: float | None, risk: float, cost: float) -> str:
    """Cause la plus probable. `risk` : écart entre l'achat et le stop, `best` : meilleur écart atteint."""
    if ret > 0:
        if origin == "take_profit":
            return "objectif"
        return "gain_rendu" if best and best > risk and ret < 0.4 * best else "tendance_suivie"
    if -ret <= cost * 1.5:
        return "frais"
    if best is not None and best >= risk * 0.8:
        return "gain_perdu"
    return "faux_signal" if origin == "stop_loss" else "perte_limitee"


def review_sales(md: MarketData, uid: int) -> int:
    """Bilan des ventes de l'IA qui n'en ont pas encore. Rejouable : une coupure ne fait perdre aucune leçon."""
    done = 0
    with session_scope() as s:
        todo = list(s.scalars(select(Trade).where(Trade.side == "sell", Trade.managed_by == "auto", Trade.origin.in_(("auto", "stop_loss", "take_profit")), Trade.strategy != "",
                                                  Trade.executed_at > utcnow() - timedelta(days=90), Trade.id.not_in(select(Lesson.trade_id))).order_by(Trade.id).limit(10)))
    for t in todo:
        with session_scope() as s:
            buy = s.scalar(select(Trade).where(Trade.symbol == t.symbol, Trade.side == "buy", Trade.executed_at <= t.executed_at, Trade.id < t.id).order_by(Trade.id.desc()).limit(1))
            a = s.get(Asset, t.symbol)
            if buy is None or a is None or t.strategy not in STRATEGIES:
                continue
            grp = group_of(t.market)
            v = active_versions(s, grp)[t.strategy]
            stop_atr = {**STRATEGIES[t.strategy].defaults, **v.params}["stop_atr"]
        best = worst = None
        risk = 0.04
        try:
            df, _ = md.get_candles(t.symbol, analysis_interval(t.market), a.provider, 520)
            at_ = ind.atr(df)
            held = df[(df.index > pd.Timestamp(buy.executed_at)) & (df.index < pd.Timestamp(t.executed_at))]
            hi, lo = [buy.fill_price, t.fill_price, *held["high"]], [buy.fill_price, t.fill_price, *held["low"]]
            best, worst = max(hi) / buy.fill_price - 1, min(lo) / buy.fill_price - 1
            before = at_[at_.index <= pd.Timestamp(buy.executed_at)]
            if len(before) and before.iloc[-1] == before.iloc[-1]:
                risk = float(stop_atr * before.iloc[-1] / buy.fill_price)
        except DataError as e:
            log.info("Bilan de %s sans bougies : %s", t.symbol, e)
        ret = t.realized_pct or 0.0
        cost = (buy.fee_eur + t.fee_eur + buy.slippage_eur + t.slippage_eur) / max(buy.notional_eur, 1e-9)
        tag = diagnose(t.origin, ret, best, risk, cost)
        hours = (t.executed_at - buy.executed_at).total_seconds() / 3600
        name = STRATEGIES[t.strategy].name
        won = ret > 0
        with session_scope() as s:
            if s.scalar(select(Lesson.id).where(Lesson.trade_id == t.id)):
                continue
            old = live_for(live_stats(s, grp), t.strategy, t.regime or buy.regime)
            record(s, symbol=t.symbol, market=t.market, strategy=t.strategy, regime=buy.regime, bar_ts=_signal_bar(buy), ret=ret, source="trade")
            s.flush()
            new = live_for(live_stats(s, grp), t.strategy, t.regime or buy.regime)
            detail = f"{name}, {_span(hours)} de détention, résultat {_pc(ret)}."
            if best is not None:
                detail += f" Au mieux {_pc(best)}, au pire {_pc(worst)}."
            row = Lesson(trade_id=t.id, at=t.executed_at, symbol=t.symbol, market=t.market, grp=grp, strategy=t.strategy, regime=buy.regime, won=won, pnl_eur=t.realized_pnl_eur or 0,
                         ret=ret, best=best, worst=worst, hours=hours, tag=tag, title=f"{a.name} : {CAUSES[tag][0].lower() + CAUSES[tag][1:]}", detail=detail, entry_price=buy.fill_price,
                         exit_price=t.fill_price, review_at=t.executed_at + SECOND_LOOK[grp])
            s.add(row)
            s.flush()
            acts = [_trust(name, old, new)]
            if not won and (rest := resting(s, t.symbol, t.market)):
                acts.append(f"{a.name} est laissé de côté jusqu'au {rest[0]:%d/%m à %H:%M} UTC" + (f" ({rest[1]} pertes de suite)" if rest[1] > 1 else "") + ".")
            row.action = " ".join(acts)
            emit("lesson", row.title, row.action, t.symbol, won=won, pct=ret, pnl=row.pnl_eur)
        done += 1
    return done


def _signal_bar(buy: Trade) -> datetime:
    """L'identifiant d'un achat de l'IA contient l'heure de la bougie qui l'a déclenché."""
    from datetime import timezone
    try:
        return datetime.fromtimestamp(int(buy.client_order_id.rsplit(":", 1)[1]), timezone.utc)
    except (IndexError, ValueError):
        return buy.executed_at


def _span(h: float) -> str:
    return f"{h * 60:.0f} min" if h < 1 else f"{h:.0f} h" if h < 48 else f"{h / 24:.0f} jours"


def _trust(name: str, old: Live | None, new: Live | None) -> str:
    if new is None:
        return ""
    if new.paused:
        return f"{name} est mise en pause : {new.n} signaux suivis, {_pc(new.mean)} en moyenne."
    before, after = (old.adj if old else 0) * 100, new.adj * 100
    if abs(after - before) < 0.05:
        return f"Confiance dans {name} inchangée."
    gap = f"{abs(after - before):.1f}".replace(".", ",")
    return f"Confiance dans {name} : {'+' if after > before else '-'}{gap} point{'s' if abs(after - before) >= 2 else ''} sur 100."


def second_look(md: MarketData) -> int:
    """Quelques jours après la vente : fallait-il garder la position ?"""
    with session_scope() as s:
        due = list(s.execute(select(Lesson, Asset.provider, Asset.name).join(Asset, Asset.symbol == Lesson.symbol).where(Lesson.review_at < utcnow()).order_by(Lesson.review_at).limit(5)))
    for les, provider, name in due:
        try:
            df, _ = md.get_candles(les.symbol, analysis_interval(les.market), provider, 520)
            upto = df[df.index <= pd.Timestamp(les.review_at)]
            if upto.empty:
                continue
            after = float(upto["close"].iloc[-1] / les.exit_price - 1)
        except DataError:
            if utcnow() - les.review_at < timedelta(days=15):
                continue
            after = None
        with session_scope() as s:
            row = s.get(Lesson, les.id)
            row.review_at, row.after = None, after
            if after is None:
                continue
            stopped = not row.won and row.tag in ("faux_signal", "gain_perdu")
            if stopped and row.exit_price * (1 + after) > row.entry_price:
                row.detail += f" Second regard : le cours est ensuite remonté au-dessus du prix d'achat ({_pc(after)}). Le stop était trop serré."
            elif after < -0.01:
                row.detail += f" Second regard : le cours a encore baissé ({_pc(after)}). Vendre était juste."
            elif after > 0.02:
                row.detail += f" Second regard : le cours a continué de monter ({_pc(after)}). La vente était trop tôt."
            else:
                row.detail += f" Second regard : le cours a peu bougé depuis ({_pc(after)})."
    return len(due)


# --- Hypothèses pour la séance hebdomadaire --------------------------------------------
def hypotheses(s: Session, grp: str, key: str, params: dict) -> list[tuple[dict, str]]:
    """Causes répétées → réglages à essayer. Ils passent exactement la même validation que les autres candidats."""
    since = utcnow() - timedelta(days=120)
    # Une leçon par signal : plusieurs comptes ayant suivi le même achat ne comptent qu'une fois.
    seen: dict = {}
    with acting(EVERYONE):
        for x in s.scalars(select(Lesson).where(Lesson.grp == grp, Lesson.strategy == key, Lesson.at > since, Lesson.review_at.is_(None))):
            seen.setdefault((x.symbol, x.entry_price, x.at.date()), x)
    rows = list(seen.values())
    stops = [x for x in rows if not x.won and x.tag in ("faux_signal", "gain_perdu") and x.after is not None]
    early = [x for x in rows if x.won and x.after is not None]
    given = [x for x in rows if x.tag in ("gain_rendu", "gain_perdu")]
    out = []
    lo, hi = _STOPS["stop_atr"]
    back = [x for x in stops if x.exit_price * (1 + x.after) > x.entry_price]
    if len(stops) >= 4 and len(back) / len(stops) > 0.5:
        out.append(({**params, "stop_atr": min(hi, round(params["stop_atr"] * 1.4, 2))}, f"{len(back)} stops sur {len(stops)} suivis d'une remontée : stop plus large"))
    if params["take_atr"] and len(early) >= 4 and sum(x.after > 0.02 for x in early) / len(early) > 0.6:
        out.append(({**params, "take_atr": round(params["take_atr"] * 1.5, 2)}, "ventes gagnantes souvent trop tôt : objectif plus éloigné"))
    if params["take_atr"] and len(rows) >= 6 and len(given) / len(rows) > 0.5:
        out.append(({**params, "take_atr": max(1.0, round(params["take_atr"] * 0.6, 2))}, "gains souvent rendus : objectif plus proche"))
    return out


# --- Présentation -------------------------------------------------------------------------
def overview(s: Session) -> dict:
    out = []
    for grp in GROUPS:
        st = live_stats(s, grp)
        for key, meta in STRATEGIES.items():
            x = st.get((key, "all"))
            out.append({"strategy": key, "name": meta.name, "grp": grp, "group_name": GROUPS[grp]} | (asdict(x) if x else {"n": 0, "days": 0, "mean": None, "wins": None, "t": None, "adj": 0, "paused": False}))
    n = dict(s.execute(select(Experience.source, func.count()).group_by(Experience.source)).all())
    with acting(EVERYONE):
        people = s.scalar(select(func.count(func.distinct(Lesson.user_id)))) or 0
        shared = s.scalar(select(func.count()).select_from(Lesson)) or 0
    return {"strategies": out, "signals": n.get("signal", 0), "trades": n.get("trade", 0), "accounts": people, "all_lessons": shared}


def clean(s: Session) -> None:
    s.execute(delete(Experience).where(Experience.bar_ts < utcnow() - timedelta(days=400)))
