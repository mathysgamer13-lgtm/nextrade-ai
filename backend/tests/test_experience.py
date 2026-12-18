"""Ce que l'IA retient de ses gains et de ses pertes, et jusqu'où cela peut l'influencer."""
from datetime import timedelta

import pandas as pd
import pytest
from sqlalchemy import func, select

from app.brain import experience as xp
from app.brain.market import analyse, load_context
from app.db import session_scope, utcnow
from app.engine.cycle import _lessons, _resolve, run_cycle
from app.models import Asset, Decision, Experience, Lesson, Prediction, Trade
from app.tenant import acting
from app.trading.broker import Broker, Order
from app.trading.valuation import get_portfolio


def days(rets, per_day=1):
    return [(utcnow() - timedelta(days=i), r) for i, r in enumerate(rets) for _ in range(per_day)]


def test_confiance_bornee_et_progressive():
    one, many, good = xp.measure(days([-0.05]), "crypto"), xp.measure(days([-0.03] * 12), "crypto"), xp.measure(days([0.03] * 12), "crypto")
    assert -0.02 < one.adj < 0 and not one.paused  # une seule perte ne change presque rien
    assert many.paused and -0.2 <= many.adj < 5 * one.adj
    assert 0.05 < good.adj <= 0.2 and not good.paused
    # Trente signaux le même jour ne pèsent pas plus qu'une seule journée.
    assert xp.measure(days([-0.05], per_day=30), "crypto").adj == pytest.approx(one.adj)
    assert xp.measure([], "crypto") is None
    for a, lo, hi in ((-0.2, 0.5, 0.5), (0, 1, 1), (0.2, 1.5, 1.5), (0.05, 1, 1.2)):
        assert lo <= xp.size_factor({"live": {"adj": a}}) <= hi
    assert xp.size_factor({}) == 1


@pytest.mark.parametrize("origin,ret,best,tag", [
    ("take_profit", 0.10, 0.10, "objectif"), ("auto", 0.06, 0.07, "tendance_suivie"), ("auto", 0.01, 0.08, "gain_rendu"), ("stop_loss", -0.04, 0.005, "faux_signal"),
    ("stop_loss", -0.04, 0.05, "gain_perdu"), ("auto", -0.02, 0.01, "perte_limitee"), ("auto", -0.002, 0.01, "frais"), ("stop_loss", -0.04, None, "faux_signal")])
def test_causes(origin, ret, best, tag):
    assert xp.diagnose(origin, ret, best, 0.04, 0.003) == tag and tag in xp.CAUSES


def trade_and_lose(md, sym="BTCUSDT", oid=1, drop=0.95):
    b, p = Broker(md), md.providers["binance"]
    price = p.price(sym)
    with session_scope() as s:
        get_portfolio(s).ai_enabled = True
    bar = int((utcnow() - timedelta(hours=5)).timestamp())
    b.execute(Order(sym, "buy", f"auto:buy:{sym}:{bar + oid}", "auto", amount_eur=60, stop_loss=price * 0.96, strategy="breakout", regime="bull", score=66))
    with session_scope() as s:
        t = s.scalar(select(Trade).order_by(Trade.id.desc()))
        t.executed_at -= timedelta(hours=9)
    b.execute(Order(sym, "sell", f"stop_loss:{sym}:{oid}", "stop_loss", forced_price=price * drop, reason="Stop"))


def test_bilan_apres_une_perte_puis_pause(seeded):
    trade_and_lose(seeded)
    assert _lessons(seeded)["reviewed"] == 1 and _lessons(seeded)["reviewed"] == 0  # rejouable sans doublon
    with session_scope() as s:
        x = s.scalar(select(Lesson))
        assert not x.won and x.ret < 0 and x.tag in ("faux_signal", "gain_perdu") and "laissé de côté" in x.action and "Confiance" in x.action and x.review_at
        e = s.scalar(select(Experience))
        assert e.source == "trade" and e.ret == pytest.approx(x.ret) and e.strategy == "breakout"
        until, n = xp.resting(s, "BTCUSDT", "crypto")
        assert n == 1 and timedelta(hours=23) < until - utcnow() <= timedelta(hours=24) and xp.resting(s, "ETHUSDT", "crypto") is None
    with acting(2), session_scope() as s:
        assert s.scalar(select(Lesson)) is None and xp.resting(s, "BTCUSDT", "crypto")[1] == 1  # la leçon reste privée, mais la pause sert à tous les comptes
        assert s.scalar(select(func.count()).select_from(Experience)) == 1  # l'expérience est commune


def test_pertes_de_suite_pause_doublee(seeded):
    with session_scope() as s:
        for i, won in enumerate((True, False, False, False)):
            s.add(Lesson(trade_id=i, at=utcnow() - timedelta(hours=10 - i), symbol="BTCUSDT", market="crypto", grp="crypto", strategy="trend", won=won, pnl_eur=1, ret=.01, hours=1,
                         tag="frais", title="", entry_price=1, exit_price=1))
    with session_scope() as s:
        until, n = xp.resting(s, "BTCUSDT", "crypto")
        assert n == 3 and timedelta(days=3) < until - utcnow() < timedelta(days=4)


def test_l_ia_ne_rachete_pas_l_actif_en_pause(seeded):
    from app.trading.autotrader import remembered, run_entries

    from .test_engine import _signal
    trade_and_lose(seeded)
    _lessons(seeded)
    with session_scope() as s:
        s.add(_signal(price=seeded.providers["binance"].price("BTCUSDT")))
        for d in s.scalars(select(Decision)):
            d.at -= timedelta(hours=10)
    assert run_entries(Broker(seeded), remembered(set())) == []
    with session_scope() as s:
        rows = list(s.scalars(select(Decision).where(Decision.outcome == "skipped")))
        assert len(rows) == 1 and rows[0].reason.startswith("Actif en pause : 1 perte")
    run_entries(Broker(seeded), remembered(set()))
    with session_scope() as s:
        assert s.scalar(select(func.count()).select_from(Decision).where(Decision.outcome == "skipped")) == 1  # noté une seule fois


def test_signal_suivi_sans_achat(seeded):
    """Un signal non acheté nourrit aussi l'expérience ; un achat réel sur le même signal prend le dessus."""
    df = seeded.providers["binance"].frame("BTCUSDT", "4h")
    bar = df.index[len(df) - 30].to_pydatetime()
    with session_scope() as s:
        s.add(Prediction(symbol="BTCUSDT", grp="crypto", source="signal:trend:bull", bar_ts=bar, interval="4h", horizon=12, predicted_up=True, entry_price=1))
    assert _resolve(seeded)["resolved"] == 1
    with session_scope() as s:
        e = s.scalar(select(Experience))
        assert (e.strategy, e.regime, e.source, e.grp) == ("trend", "bull", "signal", "crypto")
        assert e.ret == pytest.approx(s.scalar(select(Prediction)).outcome_return)
        kw = dict(symbol="BTCUSDT", market="crypto", strategy="trend", regime="bull", bar_ts=bar)
        xp.record(s, **kw, ret=0.5, source="trade"); s.flush()
        xp.record(s, **kw, ret=0.9, source="signal"); s.flush()
        assert s.scalar(select(Experience)).ret == 0.5 and s.scalar(select(func.count()).select_from(Experience)) == 1


def test_l_experience_change_le_score_et_peut_mettre_en_pause(seeded):
    df = seeded.providers["binance"].frame("BTCUSDT", "4h").copy()
    n = len(df)
    import numpy as np
    c = 100 * np.exp(np.arange(n) * 0.001)
    c[-41:-1] = c[-42]
    c[-1] = c[-42] * 1.05
    df["close"], df["open"] = c, np.r_[c[0], c[:-1]]
    df["high"], df["low"] = df[["open", "close"]].max(axis=1) * 1.003, df[["open", "close"]].min(axis=1) * 0.997

    def look():
        with session_scope() as s:
            return analyse("BTCUSDT", "crypto", True, df, load_context(s, "crypto", 40))
    r0 = look()
    assert r0.best and r0.verdict != "avoid"
    for sign in (0.03, -0.03):
        with session_scope() as s:
            s.query(Experience).delete()
            for k in [x["strategy"] for x in r0.signals if x["invested"]]:
                for i in range(12):
                    xp.record(s, symbol=f"X{i}", market="crypto", strategy=k, regime="bull", bar_ts=utcnow() - timedelta(days=i), ret=sign, source="signal")
        r = look()
        part = next(x for x in r.components if x["label"] == "Expérience réelle")
        assert (r.score > r0.score) == (sign > 0) and (part["points"] > 0) == (sign > 0)
        assert (r.verdict == "avoid") == (sign < 0)
        assert next(x for x in r.signals if x["strategy"] == r.best)["live"]["paused"] == (sign < 0)


def test_second_regard(seeded):
    df = seeded.providers["binance"].frame("BTCUSDT", "4h")
    close = float(df["close"].iloc[-3])
    with session_scope() as s:
        s.add(Lesson(trade_id=1, at=utcnow() - timedelta(days=3), symbol="BTCUSDT", market="crypto", grp="crypto", strategy="trend", won=False, pnl_eur=-2, ret=-.04, hours=8,
                     tag="faux_signal", title="", detail="x.", entry_price=close * .95, exit_price=close * .9, review_at=df.index[-3].to_pydatetime() + timedelta(minutes=1)))
    assert xp.second_look(seeded) == 1 and xp.second_look(seeded) == 0
    with session_scope() as s:
        x = s.scalar(select(Lesson))
        assert x.review_at is None and x.after == pytest.approx(1 / .9 - 1) and "trop serré" in x.detail


def test_cause_repetee_devient_une_hypothese(seeded):
    def add(uid, i):
        with acting(uid), session_scope() as s:
            s.add(Lesson(trade_id=uid * 100 + i, at=utcnow() - timedelta(days=i + 3), symbol=f"S{i}", market="crypto", grp="crypto", strategy="trend", won=False, pnl_eur=-2, ret=-.04,
                         hours=8, tag="faux_signal", title="", entry_price=100, exit_price=96, after=0.1))
    p = {"channel": 20, "trend": 100, "adx": 18, "stop_atr": 2.5, "take_atr": 8}
    for uid in (1, 2, 3):
        add(uid, 0); add(uid, 1)
    with session_scope() as s:
        assert xp.hypotheses(s, "crypto", "trend", p) == []  # six leçons, mais deux signaux seulement
    add(1, 2); add(1, 3)
    with session_scope() as s:
        (h, why), = xp.hypotheses(s, "crypto", "trend", p)
        assert h == p | {"stop_atr": 3.5} and "4 stops sur 4" in why and xp.hypotheses(s, "classic", "trend", p) == []


def test_fil_d_activite(auth, seeded):
    run_cycle(md=seeded)
    trade_and_lose(seeded)
    _lessons(seeded)
    r = auth.get("/api/activity").json()
    kinds = {x["kind"] for x in r["items"]}
    assert {"analysis", "buy", "sell", "lesson"} <= kinds
    assert [x["at"] for x in r["items"]] == sorted((x["at"] for x in r["items"]), reverse=True)
    seen, before = [], None
    while True:  # pagination : aucun doublon
        page = auth.get("/api/activity", params={"limit": 20} | ({"before": before} if before else {})).json()
        seen += [x["id"] for x in page["items"]]
        if not page["more"]:
            break
        before = page["items"][-1]["at"]
    assert len(seen) == len(set(seen)) and len(seen) > 20
    assert {x["kind"] for x in auth.get("/api/activity?kind=lessons").json()["items"]} <= {"lesson", "learning"}
    les = auth.get("/api/lessons").json()
    assert les["items"][0]["strategy_name"] == "Cassure" and les["causes"][0]["count"] == 1 and any(x["n"] == 1 for x in les["experience"]["strategies"])
