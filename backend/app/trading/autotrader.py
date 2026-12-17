"""Auto Trader : transforme les analyses en ordres virtuels. Le Risk Manager garde le dernier mot."""
from __future__ import annotations

import logging

from sqlalchemy import select

from ..app_settings import load
from ..brain.market import Result
from ..brain.strategies import STRATEGIES
from ..data.base import DataError
from ..db import session_scope, utcnow
from ..models import Asset, Decision, Position
from ..data.service import group_of
from ..brain.versions import active_versions
from .broker import Broker, Order, OrderError, engine_state
from .risk import position_size
from .valuation import valuate

log = logging.getLogger("nextrade.auto")


def _allowed() -> bool:
    with session_scope() as s:
        st = engine_state(s)
        return st.ai_enabled


def run_exits(broker: Broker, results: list[Result]) -> list[str]:
    """Vend les positions de l'IA dont la stratégie d'origine n'est plus à l'achat."""
    by_symbol = {r.symbol: r for r in results}
    with session_scope() as s:
        held = [(p.symbol, p.strategy) for p in s.scalars(select(Position).where(Position.managed_by == "auto"))]
    out = []
    for sym, strat in held:
        r = by_symbol.get(sym)
        if r is None or strat not in STRATEGIES or r.targets.get(strat, True):
            continue
        if not _allowed():
            return out
        try:
            broker.execute(Order(sym, "sell", f"auto:sell:{sym}:{int(r.bar_ts.timestamp())}", "auto", regime=r.regime, score=r.score,
                                 reason=f"{STRATEGIES[strat].name} : signal d'achat terminé"))
            out.append(sym)
        except (OrderError, DataError) as e:
            log.info("Vente %s : %s", sym, e)
    return out


def remembered(known: set[str]) -> list[Result]:
    """Signaux encore valables trouvés lors des cycles précédents : IA alors suspendue, bourse fermée, plafond d'achats atteint."""
    from datetime import timedelta

    from ..brain.market import latest_analyses
    now = utcnow()
    out = []
    with session_scope() as s:
        if not engine_state(s).ai_enabled:
            return []
        light = latest_analyses(s, max_days=3, light=True)
        # Crypto : jusqu'à la clôture de la bougie suivante. Ailleurs : une journée de cotation, week-end compris.
        valid = [a.symbol for a in light.values() if a.symbol not in known and a.verdict in ("buy", "watch") and a.score >= 40
                 and (now - a.bar_ts < timedelta(hours=8) if a.market == "crypto" else now - a.created_at < timedelta(hours=24 if now.weekday() else 72))]
        if valid:
            full = latest_analyses(s, valid, 3)
            tradable = set(s.scalars(select(Asset.symbol).where(Asset.symbol.in_(valid), Asset.tradable, Asset.active)))
            out = [Result.from_row(a) for a in full.values() if a.symbol in tradable]
    return out


def run_entries(broker: Broker, results: list[Result]) -> list[str]:
    with session_scope() as s:
        auto, risk, fees = load(s, "auto"), load(s, "risk"), load(s, "fees")
        st = engine_state(s)
        if not st.ai_enabled or st.halted or st.data_suspended:
            return []
        held = set(s.scalars(select(Position.symbol)))
        params = {g: {k: {**STRATEGIES[k].defaults, **v.params} for k, v in active_versions(s, g).items()} for g in ("crypto", "classic")}
    picks = sorted((r for r in results if r.buyable(auto.min_score) and r.market in auto.markets and r.symbol not in held),
                   key=lambda r: r.score, reverse=True)
    out: list[str] = []
    for r in picks[: auto.max_new_per_cycle * 3]:
        if len(out) >= auto.max_new_per_cycle or not _allowed():
            break
        oid = f"auto:buy:{r.symbol}:{int(r.bar_ts.timestamp())}"
        with session_scope() as s:
            a = s.get(Asset, r.symbol)
            # Un même signal refusé n'est pas représenté à chaque cycle.
            if s.scalar(select(Decision.id).where(Decision.symbol == r.symbol, Decision.origin == "auto", Decision.side == "buy", Decision.at >= _bar_day(r)).limit(1)):
                continue
            val = valuate(s)
        try:
            q = broker.md.get_quote(a.symbol, a.provider, 60)
        except DataError as e:
            log.info("Achat %s : %s", r.symbol, e)
            continue
        if q.market_open is False:
            continue  # le signal sera réexaminé à l'ouverture
        if q.price > r.price + 1.5 * r.atr:
            continue  # le mouvement est déjà fait : acheter maintenant reviendrait à courir après le prix
        p = params[group_of(r.market)][r.best]
        stop = q.price - p["stop_atr"] * r.atr
        take = q.price + p["take_atr"] * r.atr if p["take_atr"] else None
        if stop <= 0:
            continue
        # Sans historique suffisant, la stratégie est testée avec moitié moins de risque.
        scale = 1.0 if r.proven else 0.5
        amount = round(position_size(val.equity, val.cash, val.exposure, q.price, stop, risk, fees.get(r.market), scale), 2)
        if amount < risk.min_order_eur:
            continue  # plus assez de place dans le portefeuille
        try:
            broker.execute(Order(r.symbol, "buy", oid, "auto", amount_eur=amount, stop_loss=stop, take_profit=take, strategy=r.best, regime=r.regime,
                                 score=r.score, reason=f"{STRATEGIES[r.best].name}, score {r.score:.0f}/100" + ("" if r.proven else ", taille réduite faute de recul")))
            out.append(r.symbol)
        except (OrderError, DataError) as e:
            log.info("Achat %s refusé : %s", r.symbol, e)
    return out


def _bar_day(r: Result):
    """Début de la fenêtre pendant laquelle un signal n'est proposé qu'une fois : la durée d'une bougie d'analyse."""
    from datetime import timedelta
    return utcnow() - timedelta(hours=4 if r.market == "crypto" else 20)
