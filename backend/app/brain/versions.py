"""Registre des versions de stratégies : une seule active par stratégie et famille de marché."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..backtest.engine import trade_stats
from ..db import utcnow
from ..models import StrategyStat, StrategyVersion
from .memory import remember
from .strategies import STRATEGIES

GROUPS = {"crypto": "Crypto", "classic": "Actions, ETF, devises, matières premières"}


def active_versions(s: Session, grp: str) -> dict[str, StrategyVersion]:
    rows = {v.strategy: v for v in s.scalars(select(StrategyVersion).where(StrategyVersion.grp == grp, StrategyVersion.status == "active"))}
    for key, st in STRATEGIES.items():
        if key not in rows:
            v = StrategyVersion(strategy=key, grp=grp, version=1, params=st.defaults, status="active", activated_at=utcnow(),
                                note="Réglages de départ, choisis avant toute mesure")
            s.add(v)
            rows[key] = v
    s.flush()
    return rows


def next_version(s: Session, strategy: str, grp: str) -> int:
    return (s.scalar(select(func.max(StrategyVersion.version)).where(StrategyVersion.strategy == strategy, StrategyVersion.grp == grp)) or 0) + 1


def activate(s: Session, new: StrategyVersion, why: str) -> None:
    for old in s.scalars(select(StrategyVersion).where(StrategyVersion.strategy == new.strategy, StrategyVersion.grp == new.grp,
                                                       StrategyVersion.status == "active")):
        if old is not new:
            old.status, old.retired_at = "retired", utcnow()
            new.parent_id = new.parent_id or old.id
    new.status, new.activated_at, new.retired_at = "active", utcnow(), None
    s.flush()
    remember(s, "params", f"{STRATEGIES[new.strategy].name} : version {new.version} activée ({GROUPS[new.grp]})", why,
             data={"strategy": new.strategy, "grp": new.grp, "version": new.version, "params": new.params}, shared=True)


def clustered_stats(rets: list[float], entries: list[pd.Timestamp]) -> dict:
    """Statistiques avec t-stat par semaine d'entrée.

    Trente actions achetées la même semaine ne font pas trente preuves indépendantes : on moyenne d'abord par semaine.
    """
    st = trade_stats(rets)
    if len(rets) < 3:
        return st | {"t_stat": 0.0}
    weeks = pd.Series(rets).groupby([int(t.timestamp() // 604800) for t in entries]).mean()
    sd = weeks.std(ddof=1) if len(weeks) > 2 else 0
    return st | {"t_stat": float(weeks.mean() / sd * math.sqrt(len(weeks))) if sd and sd > 0 else 0.0, "clusters": len(weeks)}


@dataclass(frozen=True)
class Evidence:
    quality: float  # 0,5 = aucune preuve ; plus haut = historique favorable ; plus bas = défavorable
    trades: int
    expectancy: float | None
    regime_specific: bool

    @property
    def enough(self) -> bool:
        return self.trades >= 30


def evidence(stats: dict[tuple[str, str], StrategyStat], strategy: str, regime: str) -> Evidence:
    row, specific = stats.get((strategy, regime)), True
    if row is None or row.trades < 20:
        row, specific = stats.get((strategy, "all")), False
    if row is None or row.trades == 0:
        return Evidence(0.5, 0, None, False)
    shrink = row.trades / (row.trades + 20)
    return Evidence(0.5 + 0.5 * float(np.tanh(row.t_stat / 2.5)) * shrink, row.trades, row.expectancy, specific)


def load_stats(s: Session, grp: str) -> dict[tuple[str, str], StrategyStat]:
    return {(r.strategy, r.regime): r for r in s.scalars(select(StrategyStat).where(StrategyStat.grp == grp))}
