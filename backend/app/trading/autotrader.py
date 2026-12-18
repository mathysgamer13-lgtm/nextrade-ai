"""Auto Trader : transforme les analyses en ordres virtuels. Le Risk Manager garde le dernier mot."""
from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import select

from ..app_settings import load
from ..brain.experience import resting, size_factor
from ..data.service import group_of
from . import judgment
from ..data import news
from ..brain.market import Result
from ..brain.strategies import STRATEGIES
from ..data.base import DataError
from ..db import session_scope, utcnow
from ..events import emit
from ..notify import notify
from ..models import Asset, Decision, Position
from ..brain.versions import active_versions
from .broker import Broker, Order, OrderError, engine_state
from .risk import position_size
from .valuation import get_portfolio, valuate

log = logging.getLogger("nextrade.auto")


def _allowed() -> bool:
    with session_scope() as s:
        return get_portfolio(s).ai_enabled


class Skips:
    """Signaux écartés avant même de proposer un ordre. Chaque motif n'est noté qu'une fois par signal."""

    def __init__(self):
        with session_scope() as s:
            self.known = {(d, r.split(" : ")[0]) for d, r in s.execute(select(Decision.symbol, Decision.reason).where(
                Decision.outcome == "skipped", Decision.at > utcnow() - timedelta(hours=20)))}

    def add(self, r: Result, why: str, detail: str = "") -> None:
        if (r.symbol, why) in self.known:
            return
        self.known.add((r.symbol, why))
        text = f"{why} : {detail}" if detail else why
        with session_scope() as s:
            s.add(Decision(symbol=r.symbol, side="buy", origin="auto", outcome="skipped", reason=text, strategy=r.best, score=r.score))
            a = s.get(Asset, r.symbol)
        emit("skipped", f"Pas d'achat : {a.name if a else r.symbol}", text, r.symbol, score=r.score)


def run_exits(broker: Broker, results: list[Result]) -> list[str]:
    """Vend les positions de l'IA dont la stratégie d'origine n'est plus à l'achat, ou qui ont atteint le gain demandé."""
    by_symbol = {r.symbol: r for r in results}
    with session_scope() as s:
        held = [(p.symbol, p.strategy) for p in s.scalars(select(Position).where(Position.managed_by == "auto"))]
        take = load(s, "mandate").take_gain
        rich = [(i["position"].symbol, i["position"].id, i["pnl_pct"]) for i in valuate(s).items if i["position"].managed_by == "auto"] if take else []
    out = []
    for sym, pid, gain in rich:
        if gain < take or not _allowed():
            continue
        try:
            broker.execute(Order(sym, "sell", f"auto:gain:{sym}:{pid}", "auto", reason=f"Bénéfice encaissé à {gain * 100:+.1f} %, comme demandé"))
            out.append(sym)
        except (OrderError, DataError) as e:
            log.info("Vente %s : %s", sym, e)
    held = [h for h in held if h[0] not in out]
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
    """Signaux encore valables trouvés lors des cycles précédents : IA alors suspendue, bourse fermée, plafond d'achats atteint. Communs à tous les comptes."""
    from ..brain.market import latest_analyses
    now = utcnow()
    out = []
    with session_scope() as s:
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
        auto, risk, fees, mandate = load(s, "auto"), load(s, "risk"), load(s, "fees"), load(s, "mandate")
        pf = get_portfolio(s)
        if not pf.ai_enabled or pf.halted or engine_state(s).data_suspended:
            return []
        if mandate.goal_eur and valuate(s).equity - mandate.goal_from >= mandate.goal_eur:
            notify("strategy", "Objectif atteint", "L'IA garde ses positions et n'achète plus rien. Dites-lui votre prochain objectif pour qu'elle reprenne.", "/parler", dedupe_minutes=10080)
            return []
        held = set(s.scalars(select(Position.symbol)))
        params = {g: {k: {**STRATEGIES[k].defaults, **v.params} for k, v in active_versions(s, g).items()} for g in ("crypto", "classic")}
        defensive = {g: judgment.mood(s, g)[0] for g in ("crypto", "classic")}
    # Un actif demandé par l'utilisateur passe en premier et avec cinq points d'exigence en moins ; tous les autres contrôles restent.
    # Marché défavorable dans son ensemble : cinq points d'exigence en plus et des montants plus petits, comme un trader qui réduit la voilure.
    need = lambda r: auto.min_score - (5 if r.symbol in mandate.prefer else 0) + (5 if defensive[group_of(r.market)] else 0)  # noqa: E731
    rotated = False
    picks = sorted((r for r in results if r.buyable(need(r)) and r.market in auto.markets and r.symbol not in held and r.symbol not in mandate.avoid),
                   key=lambda r: (r.symbol in mandate.prefer, r.score), reverse=True)
    out: list[str] = []
    skips = Skips()
    for r in sorted(results, key=lambda r: r.score, reverse=True)[:40]:
        best = next((x for x in r.signals if x["strategy"] == r.best), None)
        if not best or not best["fresh"] or r.market not in auto.markets or r.symbol in held:
            continue
        if r.symbol in mandate.avoid:
            skips.add(r, "Consigne", "vous avez demandé d'éviter cet actif")
        elif (best.get("live") or {}).get("paused"):
            skips.add(r, "Stratégie en pause", f"{best['name']} perd en ce moment, {best['live']['mean'] * 100:+.1f} % par signal".replace(".", ","))
        elif best["quality"] < 0.5:
            skips.add(r, "Stratégie perdante", f"{best['name']} a un historique défavorable sur ce marché")
        elif r.verdict != "avoid" and r.score < need(r):
            skips.add(r, "Score insuffisant", f"{r.score:.0f}/100, {need(r):.0f} exigé")
    for r in picks[: auto.max_new_per_cycle * 3]:
        if len(out) >= auto.max_new_per_cycle or not _allowed():
            break
        oid = f"auto:buy:{r.symbol}:{int(r.bar_ts.timestamp())}"
        with session_scope() as s:
            a = s.get(Asset, r.symbol)
            # Un même signal refusé n'est pas représenté à chaque cycle.
            if s.scalar(select(Decision.id).where(Decision.symbol == r.symbol, Decision.origin == "auto", Decision.side == "buy", Decision.outcome != "skipped", Decision.at >= _bar_day(r)).limit(1)):
                continue
            rest = resting(s, r.symbol, r.market)
            val = valuate(s)
        with session_scope() as s:
            press = news.mood(s, r.symbol)
        if press["count"] >= 2 and press["score"] <= -0.35:
            skips.add(r, "Mauvaises nouvelles", f"« {press['top']['title'][:120]} » ({press['top']['source']})")
            continue
        if rest:
            skips.add(r, "Actif en pause", f"{rest[1]} perte{'s' if rest[1] > 1 else ''} de suite, réexaminé après le {rest[0]:%d/%m à %H:%M} UTC")
            continue
        try:
            q = broker.md.get_quote(a.symbol, a.provider, 60)
        except DataError as e:
            log.info("Achat %s : %s", r.symbol, e)
            continue
        if q.market_open is False:
            skips.add(r, "Marché fermé", "le signal sera réexaminé à l'ouverture")
            continue  # le signal sera réexaminé à l'ouverture
        if q.price > r.price + 1.5 * r.atr:
            skips.add(r, "Trop tard", "le cours a déjà trop monté depuis le signal")
            continue  # le mouvement est déjà fait : acheter maintenant reviendrait à courir après le prix
        p = params[group_of(r.market)][r.best]
        stop = q.price - p["stop_atr"] * r.atr
        take = None  # pas d'objectif fixe : les gains sont gérés au jugement (encaissement partiel et stop suiveur)
        if stop <= 0:
            continue
        # Sans historique suffisant, la stratégie est testée avec moitié moins de risque.
        scale = 1.0 if r.proven else 0.5
        # L'expérience réelle module ensuite ce montant, sans jamais dépasser le risque autorisé.
        factor = size_factor(next(x for x in r.signals if x["strategy"] == r.best))
        scale = min(1.0, scale * factor) * (0.6 if defensive[group_of(r.market)] else 1.0)

        def size():
            with session_scope() as s:
                v = valuate(s)
            x = round(position_size(v.equity, v.cash, v.exposure, q.price, stop, risk, fees.get(r.market), scale), 2)
            return round(min(x, mandate.max_order_eur or x, v.cash - mandate.reserve_eur), 2)
        amount = size()
        if amount < risk.min_order_eur and not rotated and r.score >= need(r) + 10 and judgment.rotate(broker, r.symbol, a.name, r.score):
            rotated, amount = True, size()
        if amount < risk.min_order_eur:
            skips.add(r, "Portefeuille plein", "plus assez de liquidités ou plafond d'investissement atteint")
            continue  # plus assez de place dans le portefeuille
        try:
            broker.execute(Order(r.symbol, "buy", oid, "auto", amount_eur=amount, stop_loss=stop, take_profit=take, strategy=r.best, regime=r.regime,
                                 score=r.score, reason=f"{STRATEGIES[r.best].name}, score {r.score:.0f}/100" + ("" if r.proven else ", taille réduite faute de recul")
                                 + (", actualités favorables" if press["count"] >= 2 and press["score"] >= 0.35 else "")
                                 + (", montant relevé par l'expérience" if factor > 1.05 else ", montant réduit par l'expérience" if factor < 0.95 else "")))
            out.append(r.symbol)
        except (OrderError, DataError) as e:
            log.info("Achat %s refusé : %s", r.symbol, e)
    return out


def _bar_day(r: Result):
    """Début de la fenêtre pendant laquelle un signal n'est proposé qu'une fois : la durée d'une bougie d'analyse."""
    return utcnow() - timedelta(hours=4 if r.market == "crypto" else 20)
