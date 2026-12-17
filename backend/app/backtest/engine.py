"""Simulateur historique.

Garanties contre le biais d'anticipation :
- le signal calculé à la clôture de t est exécuté à l'ouverture de t+1 ;
- stop et objectif sont calculés avec la volatilité connue à t ;
- si le stop et l'objectif sont touchés dans la même bougie, on retient le stop ;
- un saut de cours à travers le stop est exécuté au prix d'ouverture, plus défavorable.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..brain import indicators as ind
from ..brain.strategies import positions


@dataclass
class SimTrade:
    entry_i: int
    exit_i: int
    entry: float
    exit: float
    ret: float  # net de frais et de slippage
    reason: str
    regime: str


@dataclass
class SimResult:
    equity: np.ndarray
    trades: list[SimTrade] = field(default_factory=list)
    open_trade: bool = False
    exposure: float = 0.0
    fees: float = 0.0


def simulate(df: pd.DataFrame, target: np.ndarray, atr: np.ndarray, regimes: np.ndarray, *, stop_atr: float, take_atr: float,
             fee: float, slippage: float, start: int = 0, capital: float = 1.0) -> SimResult:
    """Simule une position à la fois, 100 % du capital. `start` : première bougie où une entrée est permise."""
    o, h, l, c = (df[k].to_numpy(float).tolist() for k in ("open", "high", "low", "close"))
    tgt, a = np.asarray(target).tolist(), np.asarray(atr, float).tolist()
    n = len(c)
    equity = np.empty(n)
    cash, qty, entry, stop, take, ei = capital, 0.0, 0.0, 0.0, math.inf, -1
    entry_value, armed, bars_in, fees = 0.0, True, 0, 0.0
    trades: list[SimTrade] = []

    for i in range(n):
        if i > start:
            want = tgt[i - 1]
            if not want:
                armed = True  # après un stop, on attend un nouveau signal avant de racheter
            price, reason = None, ""
            if qty:
                if not want:
                    price, reason = o[i], "signal"
                elif o[i] <= stop:
                    price, reason = o[i], "stop"
            elif want and armed and a[i - 1] == a[i - 1] and a[i - 1] > 0:
                entry = o[i] * (1 + slippage)
                entry_value = cash
                fees += cash * fee
                qty = cash * (1 - fee) / entry
                stop = entry - stop_atr * a[i - 1]
                take = entry + take_atr * a[i - 1] if take_atr else math.inf
                cash, ei, armed = 0.0, i, False
            if qty and price is None:
                if l[i] <= stop:
                    price, reason = min(stop, o[i]), "stop"
                elif h[i] >= take:
                    price, reason = max(take, o[i]), "objectif"
            if qty and price is not None:
                fill = price * (1 - slippage)
                gross = qty * fill
                fees += gross * fee
                cash = gross * (1 - fee)
                trades.append(SimTrade(ei, i, entry, fill, cash / entry_value - 1, reason, str(regimes[max(ei - 1, 0)])))
                qty = 0.0
        if qty:
            bars_in += 1
        equity[i] = cash + qty * c[i]
    return SimResult(equity, trades, qty > 0, bars_in / max(1, n - start), fees)


def warmup(params: dict) -> int:
    return int(max([60, *[v for k, v in params.items() if k in ("trend", "filter", "slow", "window", "channel", "lookback")]])) + 10


def run_strategy(df: pd.DataFrame, key: str, params: dict, *, fee: float, slippage: float, f: pd.DataFrame | None = None,
                 start: int | None = None, capital: float = 1.0) -> SimResult:
    f = ind.features(df) if f is None else f
    tgt = positions(key, df, params, f)
    return simulate(df, tgt, f["atr"].to_numpy(), f["regime"].to_numpy(), stop_atr=params["stop_atr"], take_atr=params["take_atr"],
                    fee=fee, slippage=slippage, start=warmup(params) if start is None else start, capital=capital)


def max_drawdown(equity: np.ndarray) -> float:
    if not len(equity):
        return 0.0
    return float((equity / np.maximum.accumulate(equity) - 1).min())


def trade_stats(rets: list[float]) -> dict:
    """Statistiques d'un ensemble de trades, avec t-stat : un bon rendement sur 5 trades ne prouve rien."""
    n = len(rets)
    if not n:
        return {"trades": 0, "expectancy": 0.0, "t_stat": 0.0, "win_rate": 0.0, "profit_factor": None}
    r = np.asarray(rets)
    gains, losses = r[r > 0].sum(), -r[r < 0].sum()
    sd = r.std(ddof=1) if n > 1 else 0.0
    return {"trades": n, "expectancy": float(r.mean()), "t_stat": float(r.mean() / sd * math.sqrt(n)) if sd > 0 else 0.0,
            "win_rate": float((r > 0).mean()), "profit_factor": float(gains / losses) if losses > 0 else None}


def summary(df: pd.DataFrame, res: SimResult, start: int) -> dict:
    eq = res.equity[start:]
    idx = df.index[start:]
    years = max((idx[-1] - idx[0]).total_seconds() / (365.25 * 86400), 1e-9)
    total = float(eq[-1] / eq[0] - 1)
    rets = np.diff(eq) / eq[:-1]
    per_year = len(rets) / years
    sd = rets.std()
    stats = trade_stats([t.ret for t in res.trades])
    return {
        "total_return": total,
        # Annualiser quelques semaines produirait un chiffre trompeur.
        "annual_return": float((1 + total) ** (1 / years) - 1) if years >= 0.5 and total > -1 else None,
        "max_drawdown": max_drawdown(eq), "sharpe": float(rets.mean() / sd * math.sqrt(per_year)) if sd > 0 else None,
        "volatility": float(sd * math.sqrt(per_year)), "exposure": res.exposure, "fees": res.fees,
        "bars": len(eq), "from": idx[0].isoformat(), "to": idx[-1].isoformat(), "open_trade": res.open_trade, **stats,
    }


def buy_and_hold(df: pd.DataFrame, start: int, fee: float, slippage: float, capital: float) -> SimResult:
    """Référence : achat à la première ouverture possible, frais compris, conservé jusqu'à la fin."""
    o, c = df["open"].to_numpy(float), df["close"].to_numpy(float)
    i = min(start + 1, len(c) - 1)
    qty = capital * (1 - fee) / (o[i] * (1 + slippage))
    eq = np.full(len(c), capital)
    eq[i:] = qty * c[i:]
    return SimResult(eq, [], True, 1.0, capital * fee)
