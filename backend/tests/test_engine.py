import os
import signal
import subprocess
import sys
import textwrap
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import func, select

from app.app_settings import RiskLimits, save
from app.data.base import DataError, NotFound, RateLimited
from app.db import get_engine, session_scope, utcnow
from app.engine import backup, lease
from app.engine.cycle import _data_guard, _resolve, _snapshot, run_cycle
from app.models import (Analysis, Asset, EngineRun, EngineState, MemoryEvent, Notification, Portfolio, Position, Prediction, ProviderStatus, Trade)
from app.trading.broker import Broker, Order, engine_state
from app.trading.valuation import get_portfolio


def state():
    with session_scope() as s:
        return engine_state(s)


def halted():
    with session_scope() as s:
        return get_portfolio(s).halted


def count(model, *where):
    with session_scope() as s:
        return s.scalar(select(func.count()).select_from(model).where(*where))


def test_cycle_complet(seeded):
    r = run_cycle(md=seeded)
    assert r["status"] == "ok", r
    assert r["stats"]["scan"]["analysed"] > 5 and count(Analysis) == r["stats"]["scan"]["analysed"]
    assert state().last_cycle_at and state().lease_until < utcnow()
    with session_scope() as s:
        assert s.scalar(select(EngineRun)).status == "ok"
        assert s.get(Asset, "OR.PA") or s.get(Asset, "AMD")  # découverte automatique


def test_l_ia_achete_seule_puis_respecte_la_suspension(seeded):
    """Tendance haussière nette et cassure : l'IA doit acheter ; une fois suspendue, plus rien."""
    b = seeded.providers["binance"]
    for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
        df = b.frame(sym, "4h").copy()
        n = len(df)
        rng = np.random.default_rng(len(sym))
        c = np.r_[100 * np.exp(np.cumsum(np.full(n - 61, 0.002) + rng.normal(0, 0.006, n - 61))), np.zeros(61)]
        c[-61:-1] = c[-62] * (1 + 0.01 * np.sin(np.arange(60) / 3))
        c[-1] = c[-62] * 1.03
        df["close"] = c
        df["open"] = np.r_[c[0], c[:-1]]
        df["high"], df["low"] = df[["open", "close"]].max(axis=1) * 1.002, df[["open", "close"]].min(axis=1) * 0.998
        df.iloc[-1, df.columns.get_loc("volume")] = df["volume"].mean() * 3
        b.frames[(sym, "4h")] = df
    with session_scope() as s:
        save(s, "risk", RiskLimits(max_correlation=1.0))
    run_cycle(md=seeded)
    assert count(Trade) == 0  # IA suspendue par défaut
    with session_scope() as s:
        get_portfolio(s).ai_enabled = True
        for a in s.scalars(select(Asset)):
            a.last_analyzed_at = None
    r = run_cycle(md=seeded)
    assert r["stats"]["scan"]["bought"], r
    with session_scope() as s:
        t = s.scalar(select(Trade))
        p = s.scalar(select(Position).where(Position.symbol == t.symbol))
        assert t.origin == "auto" and p.stop_loss < t.fill_price and p.take_profit is None and p.managed_by == "auto"
        loss = p.qty * (t.fill_price - p.stop_loss) * t.fx
        assert loss <= 10  # 1 % du capital
        n = s.scalar(select(func.count()).select_from(Trade))
        assert s.scalar(select(Prediction).where(Prediction.source == "ensemble"))
        for a in s.scalars(select(Asset)):
            a.last_analyzed_at = None
    run_cycle(md=seeded)  # même bougie : aucun achat en double
    with session_scope() as s:
        per = dict(s.execute(select(Trade.symbol, func.count()).group_by(Trade.symbol)).all())
        assert all(v == 1 for v in per.values()) and sum(per.values()) >= n


def test_un_seul_moteur_a_la_fois(seeded):
    assert lease.acquire("A") and not lease.acquire("B")
    assert run_cycle(md=seeded, owner="B") == {"status": "busy"}
    assert lease.renew("A") and not lease.renew("B")
    with session_scope() as s:
        s.get(EngineState, 1).lease_until = utcnow() - timedelta(seconds=1)
    assert lease.acquire("B") and not lease.renew("A")


def test_processus_tue_puis_reprise(seeded, tmp_path):
    """Tue réellement le moteur (SIGKILL) au milieu d'un cycle, puis vérifie la reprise."""
    code = textwrap.dedent("""
        import os, signal
        from app.data.service import MarketData
        from app.engine.cycle import run_cycle
        from tests.fakes import FakeProvider
        ps = {n: FakeProvider(n) for n in ("binance", "kraken", "yahoo")}
        orig, n = ps["binance"].candles, [0]
        def boom(*a, **k):
            n[0] += 1
            if n[0] == 4: os.kill(os.getpid(), signal.SIGKILL)
            return orig(*a, **k)
        ps["binance"].candles = boom
        run_cycle(md=MarketData(ps), owner="victime")
    """)
    b = Broker(seeded)
    with session_scope() as s:
        for a in s.scalars(select(Asset).where(Asset.market != "crypto")):
            a.active = False
    price = seeded.providers["binance"].price("BTCUSDT")
    b.execute(Order("BTCUSDT", "buy", "avant", amount_eur=100, stop_loss=price * 0.96))
    cash = None
    with session_scope() as s:
        cash = s.get(Portfolio, 1).cash
    env = os.environ | {"DATABASE_URL": get_engine().url.render_as_string(hide_password=False)}
    p = subprocess.run([sys.executable, "-c", code], env=env, cwd=os.path.dirname(os.path.dirname(__file__)), capture_output=True, text=True)
    assert p.returncode == -signal.SIGKILL, p.stderr
    with session_scope() as s:
        assert s.scalar(select(EngineRun)).status == "running"
        st = s.get(EngineState, 1)
        assert st.lease_owner == "victime"
        st.lease_until = utcnow() - timedelta(seconds=1)  # le bail expire de lui-même après quelques minutes
    r = run_cycle(md=seeded, owner="relève")
    assert r["status"] == "ok"
    with session_scope() as s:
        assert [x.status for x in s.scalars(select(EngineRun).order_by(EngineRun.id))] == ["interrupted", "ok"]
        assert s.scalar(select(MemoryEvent).where(MemoryEvent.kind == "incident"))
        assert s.get(Portfolio, 1).cash == cash and s.scalar(select(func.count()).select_from(Position)) == 1


def test_longue_coupure_signalee(seeded):
    run_cycle(md=seeded)
    with session_scope() as s:
        s.get(EngineState, 1).last_cycle_at = utcnow() - timedelta(hours=3)
    run_cycle(md=seeded)
    assert count(Notification, Notification.title == "Moteur relancé") == 1


def test_une_etape_en_echec_n_arrete_pas_les_autres(seeded, monkeypatch):
    monkeypatch.setattr("app.engine.cycle._scan_and_trade", lambda *a: 1 / 0)
    r = run_cycle(md=seeded)
    assert r["status"] == "error" and r["stats"]["snapshot"]["equity"] == 1000
    assert count(MemoryEvent, MemoryEvent.kind == "error") == 1


def test_coupe_circuit(seeded):
    with session_scope() as s:
        s.get(Portfolio, 1).cash = 840
    _snapshot()
    assert halted() and count(Notification, Notification.kind == "risk") == 1
    _snapshot()
    assert count(Notification, Notification.kind == "risk") == 1


def test_fournisseurs_en_panne_suspendent_les_achats(seeded):
    with session_scope() as s:
        for a in s.scalars(select(Asset)):
            a.last_seen_at = utcnow()
    for p in seeded.providers.values():
        p.error = DataError("panne")
    run_cycle(md=seeded)
    assert state().data_suspended
    _data_guard(tried=10, failed=1, skipped=0, total=10)
    assert not state().data_suspended and count(Notification, Notification.title == "Données rétablies") == 1


def test_secours_kraken_puis_pause(seeded):
    seeded.providers["binance"].error = RateLimited("429", 120)
    assert seeded.get_quote("BTCUSDT", "binance", 0).provider == "kraken"
    assert not seeded.available("binance")
    n = len(seeded.providers["binance"].calls)
    seeded.get_quote("ETHUSDT", "binance", 0)
    assert len(seeded.providers["binance"].calls) == n  # en pause : plus aucun appel
    with session_scope() as s:
        assert not s.get(ProviderStatus, "binance").ok


def test_actif_inconnu_ne_penalise_pas_le_fournisseur(seeded):
    for _ in range(6):
        with pytest.raises(NotFound):
            seeded.get_quote("INCONNU", "yahoo", 0)
    assert seeded.available("yahoo")


def test_predictions_verifiees(seeded):
    df = seeded.providers["binance"].frame("BTCUSDT", "4h")
    i = len(df) - 30
    with session_scope() as s:
        for k, bar in ((1, i), (2, len(df) - 3)):
            s.add(Prediction(symbol="BTCUSDT", grp="crypto", source="ensemble", bar_ts=df.index[bar].to_pydatetime(), interval="4h", horizon=12, predicted_up=True, entry_price=1))
    assert _resolve(seeded) == {"resolved": 1, "waiting": 1}
    with session_scope() as s:
        p = s.scalar(select(Prediction).where(Prediction.resolved_at.is_not(None)))
        assert p.outcome_return == pytest.approx(df["close"].iloc[i + 12] / df["open"].iloc[i + 1] - 1 - 2 * 0.0015)


def test_sauvegarde_puis_restauration(seeded, tmp_path):
    price = seeded.providers["binance"].price("BTCUSDT")
    Broker(seeded).execute(Order("BTCUSDT", "buy", "sauv", amount_eur=100, stop_loss=price * 0.96))
    f = backup.write(str(tmp_path))
    raw = f.read_bytes()
    assert b"BTCUSDT" not in raw  # chiffrée
    with pytest.raises(RuntimeError, match="déjà des données"):
        backup.restore(str(f))
    with session_scope() as s:
        s.get(Portfolio, 1).cash = 1
    backup.restore(str(f), force=True)
    with session_scope() as s:
        assert s.get(Portfolio, 1).cash == pytest.approx(899.9)
        assert s.scalar(select(Trade)).executed_at.tzinfo
        s.add(Notification(kind="x", title="suite"))  # les identifiants automatiques repartent au bon endroit
        s.add(MemoryEvent(kind="x", title="suite"))
    f.write_bytes(raw[:-10] + b"0000000000")
    with pytest.raises(RuntimeError, match="altéré"):
        backup.restore(str(f), force=True)


def test_bougies_perimees_refusees(seeded):
    y = seeded.providers["yahoo"]
    df = y.frame("AAPL", "1d").copy()
    df.index = df.index - pd.Timedelta(days=30)
    y.frames[("AAPL", "1d")] = df
    from app.brain.market import asset_result, load_context
    with session_scope() as s:
        a, ctx = s.get(Asset, "AAPL"), load_context(s, "classic", 60)
    with pytest.raises(DataError, match="trop ancienne"):
        asset_result(seeded, a, ctx)


def test_coupure_reseau_totale_avec_les_vrais_fournisseurs(seeded, monkeypatch):
    """Clients réels, réseau coupé : le cycle se termine, rien n'est acheté et aucun actif n'est jugé disparu."""
    import httpx
    import yfinance as yf
    from yfinance.exceptions import YFTzMissingError

    from app.data.binance import BinanceProvider, KrakenProvider
    from app.data.service import MarketData
    from app.data.yahoo import YahooProvider

    def down(*a, **k):
        raise httpx.ConnectError("coupé")

    def yahoo_down(self, *a, **k):
        raise YFTzMissingError("AAPL")
    monkeypatch.setattr(yf.Ticker, "history", yahoo_down)
    monkeypatch.setattr(yf, "screen", lambda *a, **k: down())
    monkeypatch.setattr(httpx, "get", down)
    client = lambda: httpx.Client(base_url="https://test", transport=httpx.MockTransport(down))  # noqa: E731
    md = MarketData({"binance": BinanceProvider(client()), "kraken": KrakenProvider(client()), "yahoo": YahooProvider()})
    for p in md.providers.values():
        p.limiter.rate = 1e6
    with session_scope() as s:
        get_portfolio(s).ai_enabled = True
    r = run_cycle(md=md)
    assert r["status"] == "ok", r
    assert state().data_suspended and count(Trade) == 0
    with session_scope() as s:
        assert s.scalar(select(func.max(Asset.failures))) == 0
        assert not s.get(ProviderStatus, "binance").ok


def _signal(symbol="BTCUSDT", market="crypto", score=66.0, price=None, fresh=True, verdict="buy", age_h=5, **kw):
    sig = [{"strategy": "breakout", "name": "Cassure", "invested": True, "fresh": fresh, "age": 1, "quality": 0.5, "trades": 0, "expectancy": None, "enough": False, "version": 1}]
    return Analysis(symbol=symbol, market=market, interval="4h", bar_ts=utcnow() - timedelta(hours=age_h), price=price, regime="bull", score=score, verdict=verdict,
                    best_strategy="breakout", indicators={"atr": price * 0.03}, signals=sig, components=[], ml={"status": "none"}, **kw)


@pytest.mark.parametrize("change,bought", [({}, 1), ({"fresh": False}, 0), ({"age_h": 9}, 0), ({"score": 55}, 0), ({"verdict": "avoid"}, 0), ({"price": 0.9}, 0)])
def test_signal_trouve_avant_l_activation(seeded, change, bought):
    """Un signal relevé pendant que l'IA était suspendue est exécuté dès son activation, tant qu'il reste valable."""
    from app.trading.autotrader import remembered, run_entries
    price = seeded.providers["binance"].price("BTCUSDT")
    with session_scope() as s:
        s.add(_signal(**{**change, "price": price * change.get("price", 1)}))
    b = Broker(seeded)
    assert run_entries(b, remembered(set())) == []  # IA suspendue
    with session_scope() as s:
        get_portfolio(s).ai_enabled = True
    assert len(run_entries(b, remembered(set()))) == bought
    assert run_entries(b, remembered(set())) == []  # jamais deux fois


def test_jeton_stable_ecarte(seeded):
    from app.brain.market import analyse, load_context
    df = seeded.providers["binance"].frame("BTCUSDT", "4h") * 0 + 1
    df["high"], df["low"] = 1.0002, 0.9998
    with session_scope() as s:
        ctx = load_context(s, "crypto", 60)
    with pytest.raises(DataError, match="figés"):
        analyse("UUSDT", "crypto", True, df, ctx)


def test_heures_d_ouverture():
    from datetime import UTC, datetime

    from app.engine.cycle import open_now
    jeudi = lambda h, m=0: datetime(2026, 12, 17, h, m, tzinfo=UTC)  # noqa: E731
    assert open_now("BTCUSDT", "crypto", datetime(2026, 12, 19, 3, tzinfo=UTC))  # samedi, nuit
    assert not open_now("NVDA", "stock", jeudi(13, 28)) and open_now("NVDA", "stock", jeudi(15)) and not open_now("NVDA", "stock", jeudi(22))
    assert open_now("MC.PA", "stock", jeudi(9)) and not open_now("MC.PA", "stock", jeudi(17)) and not open_now("MC.PA", "stock", jeudi(7, 30))
    assert open_now("7203.T", "stock", jeudi(3)) and not open_now("7203.T", "stock", jeudi(12))
    assert open_now("NVDA", "stock", datetime(2026, 7, 16, 13, 45, tzinfo=UTC)) and not open_now("NVDA", "stock", datetime(2026, 12, 17, 14, 15, tzinfo=UTC))  # heure d'été
    assert not open_now("EURUSD=X", "forex", datetime(2026, 12, 19, 12, tzinfo=UTC)) and open_now("GC=F", "commodity", jeudi(23))
