"""Cinq stratégies indépendantes, en achat seul.

Chaque stratégie rend, pour chaque bougie close, la position souhaitée : 1 (investi) ou 0 (à l'écart).
L'exécution a toujours lieu à la bougie SUIVANTE. La même fonction sert au backtest et au trading virtuel.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from typing import Callable

import numpy as np
import pandas as pd

from . import indicators as ind


def latch(entry: pd.Series, exit_: pd.Series) -> np.ndarray:
    """Position maintenue entre un signal d'entrée et un signal de sortie ; la sortie est prioritaire."""
    e, x = entry.fillna(False).to_numpy(bool), exit_.fillna(False).to_numpy(bool)
    out = np.zeros(len(e), dtype=np.int8)
    state = 0
    for i in range(len(e)):
        if x[i]:
            state = 0
        elif e[i]:
            state = 1
        out[i] = state
    return out


def trend_following(df, f, p):
    c, long_ma = df["close"], ind.sma(df["close"], p["trend"])
    hh = df["high"].shift().rolling(p["channel"]).max()
    ll = df["low"].shift().rolling(p["channel"] // 2).min()
    return latch((c > hh) & (c > long_ma) & (f["adx"] > p["adx"]), (c < ll) | (c < long_ma))


def momentum(df, f, p):
    c = df["close"]
    roc, ma = c.pct_change(p["lookback"]), ind.sma(c, p["filter"])
    vol = f["vol20"] * np.sqrt(p["lookback"])
    return latch((roc > p["strength"] * vol) & (c > ma) & (f["rsi"] < 78), (roc < 0) | (c < ma))


def mean_reversion(df, f, p):
    c = df["close"]
    r, ma, base = ind.rsi(c, p["rsi"]), ind.sma(c, p["trend"]), ind.sma(c, 20)
    return latch((r < p["oversold"]) & (c > ma), (c > base) | (r > 60) | (c < ma * 0.95))


def breakout(df, f, p):
    c = df["close"]
    hh = df["high"].shift().rolling(p["window"]).max()
    vr = f["volume_ratio"]
    confirmed = (vr > p["volume"]) | vr.isna()  # le Forex ne publie pas de volume
    quiet = f["vol_rank"].shift() < 0.8
    return latch((c > hh) & confirmed & quiet, c < ind.ema(c, p["exit"]))


def ma_cross(df, f, p):
    fast, slow = ind.ema(df["close"], p["fast"]), ind.ema(df["close"], p["slow"])
    return latch((fast > slow) & (fast.shift() <= slow.shift()), fast < slow)


@dataclass(frozen=True)
class Strategy:
    key: str
    name: str
    description: str
    fn: Callable
    defaults: dict
    grid: dict
    bounds: dict  # limites acceptées depuis l'interface


_STOPS = {"stop_atr": (0.5, 10), "take_atr": (0, 30)}

STRATEGIES: dict[str, Strategy] = {s.key: s for s in [
    Strategy("trend", "Suivi de tendance", "Achète un plus haut quand la tendance de fond est haussière et affirmée.",
             trend_following, {"channel": 20, "trend": 100, "adx": 18, "stop_atr": 2.5, "take_atr": 8},
             {"channel": [20, 40, 55], "trend": [100, 200], "stop_atr": [2.5, 3.5]},
             {"channel": (5, 120), "trend": (20, 300), "adx": (0, 50), **_STOPS}),
    Strategy("momentum", "Momentum", "Achète les actifs dont la hausse dépasse nettement leur volatilité habituelle.",
             momentum, {"lookback": 30, "filter": 50, "strength": 0.8, "stop_atr": 2.5, "take_atr": 6},
             {"lookback": [20, 30, 60], "strength": [0.6, 1.0], "stop_atr": [2.0, 3.0]},
             {"lookback": (5, 200), "filter": (10, 300), "strength": (0, 4), **_STOPS}),
    Strategy("reversion", "Retour à la moyenne", "Achète un repli excessif dans une tendance de fond haussière.",
             mean_reversion, {"rsi": 4, "oversold": 22, "trend": 150, "stop_atr": 3, "take_atr": 4},
             {"rsi": [3, 4, 7], "oversold": [15, 25], "trend": [100, 200]},
             {"rsi": (2, 30), "oversold": (5, 45), "trend": (20, 300), **_STOPS}),
    Strategy("breakout", "Cassure", "Achète la sortie par le haut d'une zone calme, confirmée par les volumes.",
             breakout, {"window": 40, "volume": 1.3, "exit": 20, "stop_atr": 2, "take_atr": 6},
             {"window": [20, 40, 60], "volume": [1.2, 1.6], "exit": [15, 30]},
             {"window": (5, 200), "volume": (0, 5), "exit": (3, 100), **_STOPS}),
    Strategy("ma_cross", "Croisement de moyennes", "Achète quand la moyenne rapide passe au-dessus de la moyenne lente.",
             ma_cross, {"fast": 20, "slow": 50, "stop_atr": 3, "take_atr": 10},
             {"fast": [10, 20], "slow": [50, 100], "stop_atr": [2.5, 3.5]},
             {"fast": (3, 100), "slow": (10, 300), **_STOPS}),
]}


def grid(key: str) -> list[dict]:
    s = STRATEGIES[key]
    names = list(s.grid)
    return [{**s.defaults, **dict(zip(names, combo))} for combo in product(*s.grid.values())]


def validate_params(key: str, params: dict) -> dict:
    s = STRATEGIES[key]
    out = dict(s.defaults)
    for k, v in (params or {}).items():
        if k not in s.bounds:
            raise ValueError(f"Paramètre inconnu : {k}")
        lo, hi = s.bounds[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
            raise ValueError(f"{k} doit être compris entre {lo} et {hi}")
        out[k] = int(v) if isinstance(s.defaults[k], int) and k not in _STOPS else float(v)
    if key == "ma_cross" and out["fast"] >= out["slow"]:
        raise ValueError("La moyenne rapide doit être plus courte que la lente")
    return out


def positions(key: str, df: pd.DataFrame, params: dict, f: pd.DataFrame | None = None) -> np.ndarray:
    f = ind.features(df) if f is None else f
    return STRATEGIES[key].fn(df, f, {**STRATEGIES[key].defaults, **params})
