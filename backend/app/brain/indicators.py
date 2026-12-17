"""Indicateurs techniques. Chaque valeur à l'instant t n'utilise que des données connues à la clôture de t."""
from __future__ import annotations

import numpy as np
import pandas as pd


def sma(x: pd.Series, n: int) -> pd.Series:
    return x.rolling(n).mean()


def ema(x: pd.Series, n: int) -> pd.Series:
    return x.ewm(span=n, adjust=False, min_periods=n).mean()


def wilder(x: pd.Series, n: int) -> pd.Series:
    return x.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up, down = wilder(d.clip(lower=0), n), wilder(-d.clip(upper=0), n)
    out = 100 - 100 / (1 + up / down.replace(0, np.nan))
    return out.where(down != 0, 100.0).where((up != 0) | (down != 0), 50.0).where(up.notna())


def macd(close: pd.Series, fast=12, slow=26, signal=9):
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return line, sig, line - sig


def true_range(df: pd.DataFrame) -> pd.Series:
    pc = df["close"].shift()
    return pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    return wilder(true_range(df), n)


def adx(df: pd.DataFrame, n: int = 14) -> pd.Series:
    up, down = df["high"].diff(), -df["low"].diff()
    plus = up.where((up > down) & (up > 0), 0.0)
    minus = down.where((down > up) & (down > 0), 0.0)
    tr = wilder(true_range(df), n).replace(0, np.nan)
    pdi, mdi = 100 * wilder(plus, n) / tr, 100 * wilder(minus, n) / tr
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return wilder(dx.fillna(0), n)


def volume_ratio(vol: pd.Series, n: int = 20) -> pd.Series:
    """Volume rapporté à la moyenne des n bougies PRÉCÉDENTES. NaN si l'actif ne publie pas de volume (Forex)."""
    avg = vol.shift().rolling(n).mean()
    return (vol / avg.replace(0, np.nan)).replace([np.inf], np.nan)


def support_resistance(df: pd.DataFrame, k: int = 5, lookback: int = 180) -> tuple[float | None, float | None]:
    """Niveaux les plus proches issus des pivots confirmés (k bougies de chaque côté) et regroupés par proximité."""
    d = df.tail(lookback)
    if len(d) < 4 * k:
        return None, None
    hi = d["high"][d["high"] == d["high"].rolling(2 * k + 1, center=True).max()]
    lo = d["low"][d["low"] == d["low"].rolling(2 * k + 1, center=True).min()]
    price = float(d["close"].iloc[-1])
    tol = float(atr(df).iloc[-1] or price * 0.01) * 0.6
    levels: list[list[float]] = []
    for x in sorted([*hi, *lo]):
        if levels and x - np.mean(levels[-1]) <= tol:
            levels[-1].append(float(x))
        else:
            levels.append([float(x)])
    centers = [float(np.mean(c)) for c in levels]
    return (max((c for c in centers if c < price), default=None), min((c for c in centers if c > price), default=None))


def features(df: pd.DataFrame) -> pd.DataFrame:
    """Variables communes aux stratégies, au détecteur de régime et au modèle prédictif."""
    c = df["close"]
    logret = np.log(c).diff()
    out = pd.DataFrame(index=df.index)
    out["close"] = c
    out["rsi"] = rsi(c)
    line, sig, hist = macd(c)
    out["atr"] = atr(df)
    out["atr_pct"] = out["atr"] / c
    out["macd"], out["macd_signal"], out["macd_hist"] = line, sig, hist
    out["macd_norm"] = hist / out["atr"]
    for n in (20, 50, 200):
        out[f"sma{n}"] = sma(c, n)
        out[f"dist{n}"] = (c - out[f"sma{n}"]) / out["atr"]
    out["slope50"] = out["sma50"].diff(10) / out["atr"]
    for n in (5, 20, 60):
        out[f"roc{n}"] = c.pct_change(n)
    out["vol20"] = logret.rolling(20).std()
    # Rang de la volatilité dans SON PASSÉ (fenêtre glissante), jamais dans l'historique entier.
    out["vol_rank"] = out["vol20"].rolling(250, min_periods=80).rank(pct=True)
    out["adx"] = adx(df)
    out["volume_ratio"] = volume_ratio(df["volume"])
    std = c.rolling(20).std()
    out["zscore20"] = (c - out["sma20"]) / std.replace(0, np.nan)
    hh, ll = df["high"].rolling(20).max(), df["low"].rolling(20).min()
    out["range_pos"] = (c - ll) / (hh - ll).replace(0, np.nan)
    out["drawdown60"] = c / c.rolling(60).max() - 1
    out["regime"] = regime(out)
    return out


REGIMES = {"bull": "Tendance haussière", "bear": "Tendance baissière", "range": "Marché sans tendance", "stress": "Forte volatilité"}


def regime(f: pd.DataFrame) -> pd.Series:
    trend_up = (f["close"] > f["sma50"]) & (f["slope50"] > 0) & (f["adx"] > 20)
    trend_down = (f["close"] < f["sma50"]) & (f["slope50"] < 0) & (f["adx"] > 20)
    stress = (f["vol_rank"] > 0.93) & ~trend_up
    out = np.select([stress, trend_up, trend_down], ["stress", "bull", "bear"], default="range")
    s = pd.Series(out, index=f.index, dtype=object)
    s[f["sma50"].isna()] = "range"
    return s


def regime_changes(reg: pd.Series, n: int = 5) -> list[dict]:
    changed = reg[(reg != reg.shift()) & reg.shift().notna()]
    return [{"at": t.isoformat(), "regime": r} for t, r in changed.tail(n).items()][::-1]
