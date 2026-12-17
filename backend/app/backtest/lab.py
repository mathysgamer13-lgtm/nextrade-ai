"""Laboratoire : lance les simulations demandées depuis l'application."""
from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from ..app_settings import Fee
from ..brain import indicators as ind
from ..brain.strategies import STRATEGIES
from .engine import buy_and_hold, run_strategy, summary, trade_stats


def _points(idx, values, limit=400) -> list[dict]:
    step = max(1, len(values) // limit)
    keep = sorted({*range(0, len(values), step), len(values) - 1})
    return [{"t": int(idx[i].timestamp()), "v": round(float(values[i]), 4)} for i in keep]


def run_lab(df: pd.DataFrame, items: list[dict], fees: Fee, start: datetime | None, end: datetime | None, capital: float) -> dict:
    """`items` : liste de {strategy, params}. Les bougies antérieures à `start` ne servent qu'à chauffer les indicateurs."""
    if end:
        df = df[df.index <= pd.Timestamp(end) + timedelta(days=1)]
    if len(df) < 120:
        raise ValueError("Historique insuffisant : il faut au moins 120 bougies.")
    begin = int(df.index.searchsorted(pd.Timestamp(start))) if start else 0
    f = ind.features(df)
    from .engine import warmup
    s0 = max([begin, *[warmup(i["params"]) for i in items]])
    if len(df) - s0 < 60:
        raise ValueError("Période trop courte une fois les indicateurs initialisés. Choisissez une date de début plus ancienne.")
    split = s0 + int((len(df) - s0) * 0.7)
    out = []
    for it in items:
        r = run_strategy(df, it["strategy"], it["params"], fee=fees.rate, slippage=fees.slippage, f=f, start=s0, capital=capital)
        early = trade_stats([t.ret for t in r.trades if t.exit_i < split])
        late = trade_stats([t.ret for t in r.trades if t.entry_i >= split])
        out.append({
            "strategy": it["strategy"], "name": STRATEGIES[it["strategy"]].name, "params": it["params"],
            "metrics": summary(df, r, s0), "equity": _points(df.index[s0:], r.equity[s0:]),
            "stability": {"split": df.index[split].isoformat(), "first": early, "second": late},
            "trades": [{"entry_at": df.index[t.entry_i].isoformat(), "exit_at": df.index[t.exit_i].isoformat(),
                        "entry": t.entry, "exit": t.exit, "ret": t.ret, "reason": t.reason, "regime": t.regime}
                       for t in r.trades[-200:]],
            "warnings": _warnings(r, early, late),
        })
    bh = buy_and_hold(df, s0, fees.rate, fees.slippage, capital)
    return {"results": out, "benchmark": {"metrics": summary(df, bh, s0), "equity": _points(df.index[s0:], bh.equity[s0:])},
            "requested_start": start.isoformat() if start else None, "start": df.index[s0].isoformat(), "end": df.index[-1].isoformat()}


def _warnings(r, early, late) -> list[str]:
    w = []
    n = len(r.trades)
    if n < 30:
        w.append(f"{n} transaction{'s' if n > 1 else ''} seulement : le résultat n'est pas statistiquement fiable (30 minimum conseillé).")
    if early["trades"] >= 5 and late["trades"] >= 3 and early["expectancy"] > 0 >= late["expectancy"]:
        w.append("Gagnante sur les premiers 70 % de la période, perdante ensuite : signe possible de surapprentissage.")
    return w


def np_safe(x):
    """Rend un résultat sérialisable en JSON strict (sans NaN ni infini)."""
    if isinstance(x, dict):
        return {k: np_safe(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [np_safe(v) for v in x]
    if isinstance(x, (np.floating, float)):
        return float(x) if np.isfinite(x) else None
    if isinstance(x, np.integer):
        return int(x)
    if isinstance(x, np.bool_):
        return bool(x)
    return x
