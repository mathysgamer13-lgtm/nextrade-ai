"""Risk Manager : module indépendant. Reçoit un ordre et des faits, rend un avis motivé. Ne modifie rien."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
import pandas as pd

from ..app_settings import Fee, RiskLimits
from ..data.base import Quote


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


@dataclass
class OrderFacts:
    symbol: str
    market: str
    side: str
    origin: str  # manual | auto | stop_loss | take_profit
    amount_eur: float
    price: float
    fx: float
    stop_loss: float | None
    now: datetime
    quote: Quote
    # Bougies : None signifie que les données manquent.
    last_close: float | None = None
    atr: float | None = None
    last_bar_ok: bool = False
    turnover_eur: float | None = None  # médiane du volume quotidien échangé
    # Portefeuille
    cash: float = 0.0
    equity: float = 0.0
    exposure: float = 0.0
    position_value: float = 0.0
    n_positions: int = 0
    holds: bool = False
    day_return: float = 0.0
    drawdown: float = 0.0
    trades_today: int = 0
    minutes_since_last: float | None = None
    correlations: dict[str, float] = field(default_factory=dict)
    # État du système
    halted: bool = False
    halt_reason: str = ""
    data_suspended: bool = False
    data_reason: str = ""
    ai_enabled: bool = True


@dataclass
class RiskDecision:
    approved: bool
    checks: list[Check]

    @property
    def reason(self) -> str:
        return " ; ".join(c.detail for c in self.checks if not c.ok) or "Tous les contrôles sont passés"


def quote_max_age(q: Quote) -> float:
    """Âge maximal toléré du prix. Les données différées de 15 à 20 minutes restent utilisables, et signalées."""
    return 120 if q.realtime else 45 * 60


def check_quote(q: Quote, now: datetime) -> Check:
    age = (now - q.as_of).total_seconds()
    if not np.isfinite(q.price) or q.price <= 0:
        return Check("Prix", False, "Prix absent ou invalide")
    if q.market_open is False:
        return Check("Prix", False, "Marché fermé : réessayez pendant les heures de cotation")
    if age > quote_max_age(q):
        return Check("Prix", False, f"Dernier prix vieux de {age / 60:.0f} minutes : marché fermé ou données en retard")
    return Check("Prix", True, f"Prix de {q.provider} daté de {age / 60:.0f} min" if age >= 60 else f"Prix de {q.provider} daté de {age:.0f} s")


def pct(x: float) -> str:
    return f"{x * 100:.1f} %".replace(".", ",")


def eur(x: float) -> str:
    return f"{x:,.2f} €".replace(",", " ").replace(".", ",")


class RiskManager:
    def __init__(self, limits: RiskLimits, fee: Fee):
        self.l, self.fee = limits, fee

    def evaluate(self, o: OrderFacts) -> RiskDecision:
        checks = [check_quote(o.quote, o.now)]
        add = lambda n, ok, d: checks.append(Check(n, bool(ok), d))  # noqa: E731
        if o.side == "sell":
            # Réduire le risque reste possible en toutes circonstances, tant que le prix est fiable.
            add("Position", o.holds, "Position détenue" if o.holds else "Aucune position à vendre")
            if o.last_close and o.atr and o.origin == "auto":
                gap = abs(o.price - o.last_close) / o.atr
                add("Anomalie de prix", gap <= self.l.max_price_gap_atr * 2, f"Écart de {gap:.1f} fois la volatilité habituelle")
            return self._done(checks)

        l = self.l
        add("Coupe-circuit", not o.halted, f"Coupe-circuit déclenché : {o.halt_reason}" if o.halted else "Inactif")
        if o.origin == "auto":
            add("IA active", o.ai_enabled, "IA en marche" if o.ai_enabled else "L'IA est suspendue")
        add("Qualité des données", not o.data_suspended, f"Nouveaux ordres suspendus : {o.data_reason}" if o.data_suspended else "Fournisseurs opérationnels")
        have = o.last_close is not None and o.atr is not None and o.atr > 0 and o.last_bar_ok
        add("Historique", have, "Historique à jour" if have else "Historique manquant ou périmé")
        if have:
            gap = abs(o.price - o.last_close) / o.atr
            add("Anomalie de prix", gap <= l.max_price_gap_atr, f"Écart de {gap:.1f} fois la volatilité habituelle depuis la dernière clôture (maximum {l.max_price_gap_atr:g})")

        add("Montant minimal", o.amount_eur >= l.min_order_eur, f"{eur(o.amount_eur)} demandés, minimum {eur(l.min_order_eur)}")
        cost = o.amount_eur + max(o.amount_eur * self.fee.rate, self.fee.minimum)
        add("Liquidités", cost <= o.cash + 1e-6, f"{eur(cost)} nécessaires frais compris, {eur(o.cash)} disponibles")
        add("Nombre de positions", o.holds or o.n_positions < l.max_positions, f"{o.n_positions} position(s) ouverte(s), maximum {l.max_positions}")
        eq = max(o.equity, 1e-9)
        w = (o.position_value + o.amount_eur) / eq
        add("Taille de la position", w <= l.max_position + 1e-6, f"{pct(w)} du capital, maximum {pct(l.max_position)}")
        x = (o.exposure + o.amount_eur) / eq
        add("Exposition totale", x <= l.max_exposure + 1e-6, f"{pct(x)} du capital investi, maximum {pct(l.max_exposure)}")

        if o.stop_loss is not None:
            valid = 0 < o.stop_loss < o.price
            dist = (o.price - o.stop_loss) / o.price if valid else 1.0
            label = f"stop à {pct(dist)}"
        else:
            valid, dist = True, min(1.0, 3 * (o.atr or o.price) / o.price)
            label = f"sans stop, perte estimée à 3 fois la volatilité ({pct(dist)})"
        if not valid:
            add("Risque de la position", False, "Le stop doit être inférieur au prix actuel")
        else:
            risk = o.amount_eur * (dist + self.fee.rate + self.fee.slippage) / eq
            add("Risque de la position", risk <= l.risk_per_trade + 1e-6, f"{pct(risk)} du capital en jeu ({label}), maximum {pct(l.risk_per_trade)}")

        add("Perte du jour", o.day_return > -l.max_daily_loss, f"{pct(o.day_return)} aujourd'hui, limite {pct(-l.max_daily_loss)}")
        add("Perte maximale", o.drawdown > -l.max_drawdown, f"{pct(o.drawdown)} depuis le plus haut, limite {pct(-l.max_drawdown)}")
        fr = 2 * max(self.fee.rate, self.fee.minimum / max(o.amount_eur, 1e-9)) + 2 * self.fee.slippage
        add("Frais", fr <= l.max_fee_ratio, f"{fr * 100:.2f} % aller-retour, maximum {l.max_fee_ratio * 100:.2f} %".replace(".", ","))
        if o.turnover_eur is None:
            # Devises au comptant : pas de volume publié, mais le marché le plus liquide du monde.
            add("Liquidité du marché", o.market == "forex" or o.origin == "manual", "Volume non publié par le fournisseur")
        else:
            add("Liquidité du marché", o.turnover_eur >= l.min_turnover_eur and o.amount_eur <= o.turnover_eur * l.max_turnover_share,
                f"{o.turnover_eur / 1e6:.1f} M€ échangés par jour".replace(".", ","))
        if o.correlations:
            sym, c = max(o.correlations.items(), key=lambda kv: kv[1])
            add("Corrélation", c <= l.max_correlation, f"{c:.2f} avec {sym}, maximum {l.max_correlation:.2f}".replace(".", ","))
        else:
            add("Corrélation", True, "Aucune autre position comparable")
        add("Ordres répétés", o.minutes_since_last is None or o.minutes_since_last >= (l.repeat_cooldown_minutes if o.origin == "auto" else 0.1),
            "Aucun ordre récent sur cet actif" if o.minutes_since_last is None else f"Dernier ordre il y a {o.minutes_since_last:.0f} min")
        add("Ordres du jour", o.trades_today < l.max_trades_per_day, f"{o.trades_today} ordre(s) aujourd'hui, maximum {l.max_trades_per_day}")
        return self._done(checks)

    @staticmethod
    def _done(checks: list[Check]) -> RiskDecision:
        return RiskDecision(all(c.ok for c in checks), checks)


def position_size(equity: float, cash: float, exposure: float, price: float, stop: float, limits: RiskLimits, fee: Fee, scale: float = 1.0) -> float:
    """Montant en euros tel que la perte au stop reste sous la limite, frais compris."""
    dist = (price - stop) / price + fee.rate + fee.slippage
    if dist <= 0:
        return 0.0
    by_risk = equity * limits.risk_per_trade * scale / dist
    room = equity * limits.max_exposure - exposure
    by_cash = (cash - fee.minimum) / (1 + fee.rate)
    return max(0.0, min(by_risk * 0.98, equity * limits.max_position * 0.98, room * 0.98, by_cash * 0.98))


def daily_closes(df: pd.DataFrame) -> pd.Series:
    c = df["close"].copy()
    c.index = c.index.normalize()
    return c.groupby(level=0).last()


def correlation(a: pd.DataFrame, b: pd.DataFrame, days: int = 90) -> float | None:
    x = pd.concat([daily_closes(a), daily_closes(b)], axis=1, join="inner").tail(days)
    r = np.log(x).diff().dropna()
    if len(r) < 30 or (r.std() == 0).any():
        return None
    return float(r.corr().iloc[0, 1])


def daily_turnover(df: pd.DataFrame, market: str, fx: float) -> float | None:
    """Médiane sur 30 jours : un pic isolé ne rend pas un actif liquide."""
    v = (df["close"] * df["volume"]).copy()
    v.index = v.index.normalize()
    d = v.groupby(level=0).sum().tail(31).iloc[:-1]
    m = float(d.median()) if len(d) else 0.0
    if m <= 0 or market in ("forex", "index"):
        return None
    if market == "commodity":
        return m * fx * 10  # volume en contrats ; un contrat couvre au moins dix unités
    return m * fx
