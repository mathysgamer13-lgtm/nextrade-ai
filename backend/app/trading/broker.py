"""Courtier virtuel : seul endroit où le portefeuille est modifié.

Ce module ne contient aucun accès à un courtier réel. Les échanges réseau (prix, taux) ont lieu AVANT la transaction ;
celle-ci commence par incrémenter `portfolio.version`, ce qui sérialise les ordres manuels et automatiques
sur PostgreSQL comme sur SQLite.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..app_settings import load
from ..brain import indicators as ind
from ..brain.market import max_bar_age
from ..brain.memory import remember
from ..data.base import DataError, Quote
from ..data.service import MarketData, analysis_interval
from ..db import session_scope, utcnow
from ..models import Asset, Decision, EngineState, Portfolio, Position, Trade
from ..events import emit
from ..notify import notify
from ..tenant import current_uid
from .risk import OrderFacts, RiskDecision, RiskManager, correlation, daily_turnover, eur, pct
from .valuation import get_portfolio, position_value, valuate

log = logging.getLogger("nextrade.broker")


class OrderError(Exception):
    def __init__(self, msg: str, checks: list | None = None):
        super().__init__(msg)
        self.checks = checks or []


@dataclass
class Order:
    symbol: str
    side: str  # buy | sell
    client_order_id: str
    origin: str = "manual"
    amount_eur: float | None = None  # achat : montant hors frais
    fraction: float = 1.0  # vente : part de la position
    stop_loss: float | None = None
    take_profit: float | None = None
    strategy: str = ""
    regime: str = ""
    score: float | None = None
    reason: str = ""
    forced_price: float | None = None  # stop ou objectif rejoué à partir des bougies
    executed_at: datetime | None = None


def engine_state(s: Session) -> EngineState:
    """État du moteur, commun à tous les comptes. L'activation de l'IA et le coupe-circuit sont dans le portefeuille de chacun."""
    e = s.get(EngineState, 1)
    if e is None:
        e = EngineState(id=1)
        s.add(e)
        s.flush()
    return e


class Broker:
    def __init__(self, md: MarketData):
        self.md = md

    # --- Préparation hors transaction -----------------------------------------
    def _market_facts(self, a: Asset, quote: Quote, fx: float, side: str, held: list[tuple[str, str, str]]) -> dict:
        out: dict = {}
        try:
            df, _ = self.md.get_candles(a.symbol, analysis_interval(a.market), a.provider, 520)
        except DataError as e:
            log.warning("Historique %s : %s", a.symbol, e)
            return out
        if len(df) < 30:
            return out
        at = float(ind.atr(df).iloc[-1])
        out |= {"last_close": float(df["close"].iloc[-1]), "atr": at if at == at else None,
                "last_bar_ok": (utcnow() - df.index[-1].to_pydatetime()).total_seconds() <= max_bar_age(a.market)}
        if side == "buy":
            out["turnover_eur"] = daily_turnover(df, a.market, fx)
            cors = {}
            for sym, market, provider in held:
                if sym == a.symbol:
                    continue
                try:
                    other, _ = self.md.get_candles(sym, analysis_interval(market), provider, 520)
                    c = correlation(df, other)
                    if c is not None:
                        cors[sym] = round(c, 3)
                except DataError:
                    continue
            out["correlations"] = cors
        return out

    def _prepare(self, o: Order):
        with session_scope() as s:
            a = s.get(Asset, o.symbol)
            if a is None:
                raise OrderError("Actif inconnu")
            if not a.tradable:
                raise OrderError("Un indice ne s'achète pas directement : choisissez un ETF qui le suit")
            held = [(p.symbol, p.market, pa.provider) for p, pa in s.execute(select(Position, Asset).join(Asset, Asset.symbol == Position.symbol))]
        try:
            quote = self.md.get_quote(a.symbol, a.provider, 15 if a.market == "crypto" else 60)
            fx = self.md.fx_to_eur(quote.currency)
        except DataError as e:
            raise OrderError(f"Prix indisponible : {e}") from e
        return a, quote, fx, self._market_facts(a, quote, fx, o.side, held)

    def preview(self, o: Order) -> dict:
        """Résultat du Risk Manager et coût estimé, sans rien exécuter."""
        a, quote, fx, facts = self._prepare(o)
        with session_scope() as s:
            fee = load(s, "fees").get(a.market)
            amount = self._amount(s, o, quote.price, fx)
            d = self._risk(s, o, a, quote, fx, facts, amount, fee)
            fill = quote.price * (1 + fee.slippage if o.side == "buy" else 1 - fee.slippage)
            return {"approved": d.approved, "reason": d.reason, "checks": [c.__dict__ for c in d.checks], "price": quote.price, "fill_price": fill,
                    "currency": quote.currency, "fx": fx, "amount_eur": amount, "qty": amount / (fill * fx) if o.side == "buy" else None,
                    "fee_eur": max(amount * fee.rate, fee.minimum), "atr": facts.get("atr"), "provider": quote.provider,
                    "as_of": quote.as_of.isoformat(), "realtime": quote.realtime}

    @staticmethod
    def _amount(s: Session, o: Order, price: float, fx: float) -> float:
        if o.side == "buy":
            return float(o.amount_eur or 0)
        p = s.scalar(select(Position).where(Position.symbol == o.symbol))
        return position_value(p, price, fx) * min(1.0, max(0.0, o.fraction)) if p else 0.0

    def _risk(self, s: Session, o: Order, a: Asset, quote: Quote, fx: float, facts: dict, amount: float, fee) -> RiskDecision:
        now = utcnow()
        val = valuate(s, {a.symbol: (quote.price, fx)})
        st, pf = engine_state(s), get_portfolio(s)
        mine = next((i for i in val.items if i["position"].symbol == a.symbol), None)
        day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        last = s.scalar(select(func.max(Trade.executed_at)).where(Trade.symbol == a.symbol))
        f = OrderFacts(symbol=a.symbol, market=a.market, side=o.side, origin=o.origin, amount_eur=amount, price=quote.price, fx=fx, stop_loss=o.stop_loss,
                       now=now, quote=quote, cash=val.cash, equity=val.equity, exposure=val.exposure, position_value=mine["value"] if mine else 0.0,
                       n_positions=len(val.items), holds=mine is not None, day_return=val.day_return, drawdown=val.drawdown,
                       trades_today=s.scalar(select(func.count()).select_from(Trade).where(Trade.executed_at >= day)) or 0,
                       minutes_since_last=(now - last).total_seconds() / 60 if last else None, halted=pf.halted, halt_reason=pf.halt_reason,
                       data_suspended=st.data_suspended, data_reason=st.data_reason, ai_enabled=pf.ai_enabled, **facts)
        return RiskManager(load(s, "risk"), fee).evaluate(f)

    # --- Exécution ----------------------------------------------------------------
    def execute(self, o: Order) -> Trade:
        protective = o.origin in ("stop_loss", "take_profit")
        with session_scope() as s:
            if (t := s.scalar(select(Trade).where(Trade.client_order_id == o.client_order_id))) is not None:
                return t
        a, quote, fx, facts = self._prepare(o) if not protective else self._prepare_protective(o)
        rejected: RiskDecision | None = None
        try:
            with session_scope() as s:
                get_portfolio(s)
                s.execute(update(Portfolio).where(Portfolio.id == current_uid()).values(version=Portfolio.version + 1))  # verrou
                pf = s.get(Portfolio, current_uid(), populate_existing=True)
                if (t := s.scalar(select(Trade).where(Trade.client_order_id == o.client_order_id))) is not None:
                    return t
                fee = load(s, "fees").get(a.market)
                amount = self._amount(s, o, quote.price, fx)
                pos = s.scalar(select(Position).where(Position.symbol == a.symbol))
                if o.origin == "auto":
                    # L'IA ne touche jamais à une position gérée à la main.
                    if pos is not None and pos.managed_by != "auto":
                        raise OrderError("Position gérée manuellement : l'IA n'y touche pas")
                    if o.side == "buy" and pos is not None:
                        raise OrderError("Position déjà ouverte")
                if protective:
                    if pos is None:
                        raise OrderError("Position déjà fermée")
                    checks = []
                else:
                    d = self._risk(s, o, a, quote, fx, facts, amount, fee)
                    checks = [c.__dict__ for c in d.checks]
                    if not d.approved:
                        rejected = d
                if rejected is None:
                    t = self._buy(s, pf, pos, o, a, quote, fx, amount, fee) if o.side == "buy" else self._sell(s, pf, pos, o, a, quote, fx, fee)
                    s.add(t)
                    s.flush()
                    s.add(Decision(symbol=a.symbol, side=o.side, origin=o.origin, outcome="executed", amount_eur=t.notional_eur, reason=o.reason,
                                   checks=checks, strategy=t.strategy, score=o.score, trade_id=t.id))
                    self._roll(s, pf)
        except IntegrityError:
            # Deux moteurs ont tenté le même ordre : l'identifiant unique n'en laisse passer qu'un.
            with session_scope() as s:
                if (t := s.scalar(select(Trade).where(Trade.client_order_id == o.client_order_id))) is not None:
                    return t
            raise
        if rejected is not None:
            with session_scope() as s:
                s.add(Decision(symbol=a.symbol, side=o.side, origin=o.origin, outcome="rejected", amount_eur=amount, reason=rejected.reason,
                               checks=[c.__dict__ for c in rejected.checks], strategy=o.strategy, score=o.score))
            emit("rejected", f"{'Achat' if o.side == 'buy' else 'Vente'} refusé{'' if o.side == 'buy' else 'e'} : {a.name}", rejected.reason, a.symbol, origin=o.origin, score=o.score)
            raise OrderError(rejected.reason, [c.__dict__ for c in rejected.checks])
        self._announce(t, a)
        return t

    def _prepare_protective(self, o: Order):
        """Stop ou objectif : le prix d'exécution est déjà connu, seul le taux de change est nécessaire."""
        with session_scope() as s:
            a = s.get(Asset, o.symbol)
            p = s.scalar(select(Position).where(Position.symbol == o.symbol))
            if a is None or p is None:
                raise OrderError("Position déjà fermée")
            ccy, last_fx = p.currency, p.last_fx
        try:
            fx = self.md.fx_to_eur(ccy)
        except DataError:
            fx = last_fx  # sortir du marché prime sur la précision du taux
        at = o.executed_at or utcnow()
        q = self.md.cached_quote(o.symbol)
        return a, Quote(o.symbol, o.forced_price, ccy, at, utcnow(), q.provider if q else a.provider, False), fx, {}

    def _buy(self, s, pf: Portfolio, pos: Position | None, o: Order, a: Asset, q: Quote, fx: float, amount: float, fee) -> Trade:
        fill = q.price * (1 + fee.slippage)
        qty = amount / (fill * fx)
        fee_eur = max(amount * fee.rate, fee.minimum)
        if pf.cash < amount + fee_eur - 1e-6:
            raise OrderError("Liquidités insuffisantes")
        pf.cash -= amount + fee_eur
        pf.fees_paid += fee_eur
        now = utcnow()
        manager = "auto" if o.origin == "auto" else "manual"
        if pos is None:
            pos = Position(symbol=a.symbol, market=a.market, currency=q.currency, qty=qty, avg_price=fill, notional_eur=amount, cost_eur=amount + fee_eur,
                           stop_loss=o.stop_loss, take_profit=o.take_profit, managed_by=manager, strategy=o.strategy, opened_at=now,
                           protected_until=now, last_price=q.price, last_fx=fx, last_price_at=q.as_of)
            s.add(pos)
        else:
            pos.avg_price = (pos.avg_price * pos.qty + fill * qty) / (pos.qty + qty)
            pos.qty += qty
            pos.notional_eur += amount
            pos.cost_eur += amount + fee_eur
            pos.managed_by = manager  # un renfort manuel reprend la main sur la position
            pos.stop_loss, pos.take_profit = o.stop_loss or pos.stop_loss, o.take_profit or pos.take_profit
            pos.last_price, pos.last_fx, pos.last_price_at = q.price, fx, q.as_of
        return Trade(client_order_id=o.client_order_id, symbol=a.symbol, market=a.market, side="buy", qty=qty, ref_price=q.price, fill_price=fill,
                     currency=q.currency, fx=fx, notional_eur=amount, fee_eur=fee_eur, slippage_eur=qty * (fill - q.price) * fx, origin=o.origin,
                     managed_by=manager, strategy=o.strategy, regime=o.regime, score=o.score, reason=o.reason, quote_provider=q.provider, quote_as_of=q.as_of)

    def _sell(self, s, pf: Portfolio, pos: Position, o: Order, a: Asset, q: Quote, fx: float, fee) -> Trade:
        frac = min(1.0, max(0.0, o.fraction))
        if frac <= 0:
            raise OrderError("Quantité invalide")
        fill = q.price * (1 - fee.slippage)
        gross = position_value(pos, fill, fx) * frac
        if frac < 1 and gross < 1:
            raise OrderError("Vente partielle inférieure à 1 €")
        fee_eur = min(gross, max(gross * fee.rate, fee.minimum))
        qty, cost = pos.qty * frac, pos.cost_eur * frac
        pnl = gross - fee_eur - cost
        pf.cash += gross - fee_eur
        pf.fees_paid += fee_eur
        pf.realized_pnl += pnl
        t = Trade(client_order_id=o.client_order_id, symbol=a.symbol, market=a.market, side="sell", qty=qty, ref_price=q.price, fill_price=fill,
                  currency=q.currency, fx=fx, notional_eur=gross, fee_eur=fee_eur, slippage_eur=qty * (q.price - fill) * fx, realized_pnl_eur=pnl,
                  realized_pct=pnl / cost if cost else 0.0, origin=o.origin, managed_by=pos.managed_by, strategy=pos.strategy, regime=o.regime, score=o.score,
                  reason=o.reason, quote_provider=q.provider, quote_as_of=q.as_of, executed_at=o.executed_at or utcnow())
        if frac >= 1 - 1e-9:
            s.delete(pos)
        else:
            pos.qty -= qty
            pos.notional_eur *= 1 - frac
            pos.cost_eur -= cost
            pos.last_price, pos.last_fx, pos.last_price_at = q.price, fx, q.as_of
        return t

    @staticmethod
    def _roll(s: Session, pf: Portfolio) -> None:
        s.flush()
        pf.peak_equity = max(pf.peak_equity, valuate(s).equity)

    @staticmethod
    def _announce(t: Trade, a: Asset) -> None:
        who = {"auto": "IA", "manual": "Manuel", "stop_loss": "Stop Loss", "take_profit": "Take Profit"}[t.origin]
        emit(t.side, f"{'Achat' if t.side == 'buy' else 'Vente'} : {a.name}", t.reason, a.symbol, origin=t.origin, amount=t.notional_eur, pnl=t.realized_pnl_eur, pct=t.realized_pct)
        if t.side == "buy":
            notify("buy", f"Achat virtuel : {a.name}", f"{who} · {eur(t.notional_eur)} à {t.fill_price:.6g} {t.currency}", f"/actif/{a.symbol}")
        else:
            kind = t.origin if t.origin in ("stop_loss", "take_profit") else "sell"
            label = {"stop_loss": "Stop Loss déclenché", "take_profit": "Take Profit déclenché"}.get(t.origin, "Vente virtuelle")
            notify(kind, f"{label} : {a.name}", f"Résultat {eur(t.realized_pnl_eur or 0)} ({pct(t.realized_pct or 0)})", "/historique")

    # --- Gestion des positions -------------------------------------------------------
    def update_protection(self, symbol: str, stop: float | None, take: float | None, managed_by: str | None) -> None:
        with session_scope() as s:
            p = s.scalar(select(Position).where(Position.symbol == symbol))
            if p is None:
                raise OrderError("Position introuvable")
            ref = p.last_price
            if stop is not None and not 0 < stop < ref:
                raise OrderError("Le stop doit être inférieur au dernier prix")
            if take is not None and take <= ref:
                raise OrderError("L'objectif doit être supérieur au dernier prix")
            p.stop_loss, p.take_profit = stop, take
            # Un nouveau seuil ne s'applique qu'à partir de maintenant, jamais aux bougies passées.
            p.protected_until = max(p.protected_until, utcnow())
            if managed_by in ("manual", "auto"):
                p.managed_by = managed_by

    def refresh_positions(self) -> dict:
        """Met à jour les prix et rejoue les seuils depuis la dernière vérification, y compris après une coupure."""
        with session_scope() as s:
            rows = [(p.symbol, p.market, p.currency, p.stop_loss, p.take_profit, p.protected_until, a.provider)
                    for p, a in s.execute(select(Position, Asset).join(Asset, Asset.symbol == Position.symbol))]
        out = {"checked": 0, "closed": [], "errors": []}
        for sym, market, ccy, stop, take, since, provider in rows:
            try:
                if market in ("stock", "etf") and (adjusted := self._apply_split(sym, provider)):
                    stop, take = adjusted
                hit = None
                until = since
                if stop or take:
                    bars = self.md.bars_since(sym, market, provider, since)
                    hit = first_touch(bars, stop, take)
                    if len(bars):
                        until = bars.index[-1].to_pydatetime() + timedelta(seconds=bars.attrs["step"])
                q = self.md.get_quote(sym, provider, 30)
                if hit is None and q.as_of > since and q.market_open is not False:
                    if stop and q.price <= stop:
                        hit = ("stop_loss", q.price, q.as_of)
                    elif take and q.price >= take:
                        hit = ("take_profit", q.price, q.as_of)
                fx = self.md.fx_to_eur(ccy)
                if hit:
                    kind, price, at = hit
                    late = (utcnow() - at).total_seconds() > 1800
                    why = f"{'Stop' if kind == 'stop_loss' else 'Objectif'} atteint le {at:%d/%m à %H:%M} UTC" + (", constaté après une interruption du moteur" if late else "")
                    self.execute(Order(sym, "sell", f"{kind}:{sym}:{int(since.timestamp())}", kind, forced_price=price, executed_at=at, reason=why))
                    out["closed"].append(sym)
                    continue
                with session_scope() as s:
                    p = s.scalar(select(Position).where(Position.symbol == sym))
                    if p:
                        p.last_price, p.last_fx, p.last_price_at = q.price, fx, q.as_of
                        if until > p.protected_until:
                            p.protected_until = until
                out["checked"] += 1
            except (DataError, OrderError) as e:
                out["errors"].append(f"{sym} : {e}")
        return out

    def _apply_split(self, sym: str, provider: str) -> tuple[float | None, float | None] | None:
        """Division d'actions pendant la détention : sans correction, elle passerait pour un krach et déclencherait le stop."""
        q = self.md.get_quote(sym, provider, 30)
        with session_scope() as s:
            p = s.scalar(select(Position).where(Position.symbol == sym))
            if p is None or 0.74 < q.price / p.last_price < 1.35:
                return None
            since = p.last_price_at
        ratio = self.md.call(provider, "split_ratio", sym, since)
        if abs(ratio - 1) < 1e-6:
            return None  # véritable mouvement de marché
        with session_scope() as s:
            s.execute(update(Portfolio).where(Portfolio.id == current_uid()).values(version=Portfolio.version + 1))
            p = s.scalar(select(Position).where(Position.symbol == sym))
            if p is None or p.last_price_at != since:
                return None
            p.qty *= ratio
            p.avg_price /= ratio
            p.stop_loss = p.stop_loss / ratio if p.stop_loss else None
            p.take_profit = p.take_profit / ratio if p.take_profit else None
            p.last_price, p.last_price_at = q.price, q.as_of
            remember(s, "trade", f"Division d'actions appliquée : {sym}", f"Quantité multipliée par {ratio:g}, prix et seuils divisés d'autant.", sym)
            return p.stop_loss, p.take_profit


def first_touch(bars, stop: float | None, take: float | None):
    """Premier seuil touché. Dans une même bougie, le stop passe avant l'objectif (hypothèse prudente)."""
    for ts, o, h, l in zip(bars.index, bars["open"], bars["high"], bars["low"]):
        at = ts.to_pydatetime()
        if stop and l <= stop:
            return "stop_loss", float(min(stop, o)), at
        if take and h >= take:
            return "take_profit", float(max(take, o)), at
    return None
