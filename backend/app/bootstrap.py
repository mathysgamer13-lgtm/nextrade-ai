"""Lignes indispensables au fonctionnement, créées une seule fois et sans collision possible."""
from __future__ import annotations

from sqlalchemy import select

from .db import session_scope, upsert, utcnow
from .models import EngineState, Portfolio, ProviderStatus, StrategyVersion


def ensure_rows() -> None:
    from .brain.strategies import STRATEGIES
    from .brain.versions import GROUPS
    now = utcnow()
    with session_scope() as s:
        upsert(s, Portfolio, dict(id=1, version=0, currency="EUR", initial_cash=1000.0, cash=1000.0, realized_pnl=0.0, fees_paid=0.0, peak_equity=1000.0,
                                  day=now.date().isoformat(), day_start_equity=1000.0, created_at=now), update=False)
        # L'IA démarre suspendue : c'est au propriétaire de l'activer.
        upsert(s, EngineState, dict(id=1, lease_owner="", ai_enabled=False, halted=False, halt_reason="", data_suspended=False, data_reason=""), update=False)
        for p in ("binance", "kraken", "yahoo", "frankfurter"):
            upsert(s, ProviderStatus, dict(provider=p, ok=True, last_error="", failures=0), update=False)
    with session_scope() as s:
        known = {(a, b) for a, b in s.execute(select(StrategyVersion.strategy, StrategyVersion.grp))}
        for g in GROUPS:
            for k, st in STRATEGIES.items():
                if (k, g) not in known:
                    upsert(s, StrategyVersion, dict(strategy=k, grp=g, version=1, params=st.defaults, status="active", metrics={}, created_at=now, activated_at=now,
                                                    note="Réglages de départ, choisis avant toute mesure"), update=False)
