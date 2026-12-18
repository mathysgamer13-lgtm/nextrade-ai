"""L'IA gère ses positions au jugement, comme un trader."""
from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from app.db import session_scope, utcnow
from app.models import Analysis, Notification, Position, Trade
from app.trading import judgment
from app.trading.broker import Broker, Order
from app.trading.valuation import get_portfolio


def analyse(sym, market="crypto", score=50.0, verdict="watch", regime="bull", atr=None, rsi=55.0, hist=1.0, price=None):
    with session_scope() as s:
        s.execute(delete(Analysis).where(Analysis.symbol == sym))
        s.add(Analysis(symbol=sym, market=market, interval="4h", bar_ts=utcnow().replace(minute=0, second=0, microsecond=0), price=price or 1.0, regime=regime, score=score,
                       verdict=verdict, best_strategy="trend", indicators={"atr": atr, "rsi": rsi, "macd_hist": hist}, signals=[], components=[{"detail": "x"}], ml={}))


def bought(md, sym="BTCUSDT", provider="binance", hours=10, amount=150):
    p = md.providers[provider].price(sym)
    with session_scope() as s:
        get_portfolio(s).ai_enabled = True
    Broker(md).execute(Order(sym, "buy", f"auto:buy:{sym}", "auto", amount_eur=amount, stop_loss=p * 0.95, strategy="trend", reason="essai"))
    with session_scope() as s:
        pos = s.scalar(select(Position).where(Position.symbol == sym))
        pos.opened_at -= timedelta(hours=hours)
        for t in s.scalars(select(Trade)):
            t.executed_at -= timedelta(hours=hours)
        return pos.avg_price, pos.last_price


def move(sym, price):
    """Fait comme si l'actif cotait `price`, sans toucher au prix d'achat."""
    with session_scope() as s:
        s.scalar(select(Position).where(Position.symbol == sym)).last_price = price


def last_reason():
    with session_scope() as s:
        return s.scalars(select(Trade).order_by(Trade.id.desc())).first().reason


def test_sort_quand_la_raison_d_acheter_disparait(seeded):
    entry, _ = bought(seeded)
    analyse("BTCUSDT", score=12, verdict="avoid", regime="bear", atr=entry * 0.02)
    assert judgment.manage(Broker(seeded)) == ["BTCUSDT"]
    assert "La situation a changé" in last_reason()
    with session_scope() as s:
        assert s.scalar(select(Position)) is None


def test_jamais_juge_trop_tot(seeded):
    entry, _ = bought(seeded, hours=1)
    analyse("BTCUSDT", score=12, verdict="avoid", regime="bear", atr=entry * 0.02)
    assert judgment.manage(Broker(seeded)) == []


def test_encaisse_la_moitie_et_releve_le_stop(seeded):
    entry, _ = bought(seeded)
    atr = entry * 0.02
    analyse("BTCUSDT", score=70, verdict="buy", atr=atr, rsi=78)
    move("BTCUSDT", entry + 3 * atr)
    b = Broker(seeded)
    with session_scope() as s:
        q0 = s.scalar(select(Position)).qty
    out = judgment.manage(b)
    assert out == ["BTCUSDT"] and "moitié" in last_reason()
    assert judgment.manage(b) == []  # une seule fois par position
    with session_scope() as s:
        p = s.scalar(select(Position))
        assert p.qty == pytest.approx(q0 / 2, rel=0.01) and p.stop_loss > entry  # le reste ne peut plus finir en perte


def test_stop_suiveur(seeded):
    entry, _ = bought(seeded)
    with session_scope() as s:
        s.scalar(select(Position)).take_profit = entry * 1.3  # ancien objectif fixe
    atr = entry * 0.02
    analyse("BTCUSDT", score=70, verdict="buy", atr=atr, rsi=60, hist=1)
    move("BTCUSDT", entry + 1.2 * atr)
    judgment.manage(Broker(seeded))
    with session_scope() as s:
        assert s.scalar(select(Position)).stop_loss == pytest.approx(entry * 1.004) and s.scalar(select(Position)).take_profit is None
    move("BTCUSDT", entry + 4 * atr)
    judgment.manage(Broker(seeded))
    with session_scope() as s:
        assert s.scalar(select(Position)).stop_loss == pytest.approx(entry + 2 * atr)
    move("BTCUSDT", entry + 3 * atr)  # le stop ne redescend jamais
    judgment.manage(Broker(seeded))
    with session_scope() as s:
        assert s.scalar(select(Position)).stop_loss == pytest.approx(entry + 2 * atr)


def test_libere_l_argent_qui_dort(seeded):
    entry, _ = bought(seeded, hours=24 * 6)
    analyse("BTCUSDT", score=40, verdict="watch", atr=entry * 0.02)
    move("BTCUSDT", entry * 1.002)
    assert judgment.manage(Broker(seeded)) == ["BTCUSDT"] and "Rien ne bouge" in last_reason()


def test_remplace_la_position_la_plus_faible(seeded):
    entry, _ = bought(seeded)
    analyse("BTCUSDT", score=30, verdict="watch", atr=entry * 0.02)
    assert not judgment.rotate(Broker(seeded), "ETHUSDT", "Ethereum", 45)  # pas assez meilleur
    assert judgment.rotate(Broker(seeded), "ETHUSDT", "Ethereum", 80)
    assert "Je remplace" in last_reason()


def test_prudence_quand_le_marche_chute(seeded):
    with session_scope() as s:
        assert not judgment.mood(s, "crypto")[0]
    analyse("BTCUSDT", regime="bear", atr=1)
    with session_scope() as s:
        assert judgment.mood(s, "crypto")[0] and not judgment.mood(s, "classic")[0]


def test_bilan_du_jour(seeded):
    bought(seeded, hours=0)
    judgment.journal()
    with session_scope() as s:
        n = s.scalars(select(Notification).order_by(Notification.id.desc())).first()
        assert n.title == "Bilan du jour" and "1 achat" in n.body
