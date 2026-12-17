import contextvars
import threading
from dataclasses import replace
from datetime import timedelta

import pandas as pd
import pytest
from sqlalchemy import select

from app.app_settings import Fee, RiskLimits, save
from app.data.base import DataError, Quote
from app.db import session_scope, utcnow
from app.models import Asset, Decision, Portfolio, Position, Trade
from app.trading.broker import Broker, Order, OrderError, engine_state, first_touch
from app.trading.risk import OrderFacts, RiskManager, position_size
from app.trading.valuation import get_portfolio, valuate


def buy(sym="BTCUSDT", amount=100.0, oid="o1", **kw):
    return Order(sym, "buy", oid, amount_eur=amount, **{"origin": "manual", **kw})


def stop_for(md, sym, pct=0.04):
    p = md.providers["binance" if sym.endswith("USDT") else "yahoo"].price(sym)
    return p * (1 - pct)


def port():
    with session_scope() as s:
        return get_portfolio(s), valuate(s)


def relax(**kw):
    with session_scope() as s:
        save(s, "risk", RiskLimits(**{"risk_per_trade": 0.05, "max_position": 0.5, "max_exposure": 1.0, "max_correlation": 1.0, "max_trades_per_day": 200, **kw}))


# --- Comptabilité ---------------------------------------------------------------
def test_achat_puis_vente_comptes_justes(seeded):
    b, p = Broker(seeded), seeded.providers["binance"]
    p.prices["BTCUSDT"] = price = p.price("BTCUSDT")
    t = b.execute(buy(stop_loss=price * 0.96))
    fx = 1 / 1.10
    assert t.fill_price == pytest.approx(price * 1.0005) and t.qty == pytest.approx(100 / (t.fill_price * fx)) and t.fee_eur == pytest.approx(0.1)
    pf, v = port()
    assert pf.cash == pytest.approx(1000 - 100.1)
    assert v.equity == pytest.approx(pf.cash + t.qty * price * fx)
    seeded._quotes.clear()
    p.prices["BTCUSDT"] = price * 1.02
    with session_scope() as s:
        s.scalar(select(Trade)).executed_at = utcnow() - timedelta(hours=1)
    t2 = b.execute(Order("BTCUSDT", "sell", "o2"))
    pf, v = port()
    assert v.exposure == 0 and pf.cash == pytest.approx(1000 + t2.realized_pnl_eur) and pf.realized_pnl == pytest.approx(t2.realized_pnl_eur)
    assert pf.fees_paid == pytest.approx(t.fee_eur + t2.fee_eur)
    assert t2.realized_pnl_eur == pytest.approx(t.qty * price * 1.02 * 0.9995 * fx * 0.999 - 100.1)


def test_vente_partielle(seeded):
    b = Broker(seeded)
    b.execute(buy(stop_loss=stop_for(seeded, "BTCUSDT")))
    with session_scope() as s:
        s.scalar(select(Trade)).executed_at = utcnow() - timedelta(hours=1)
        q0 = s.scalar(select(Position)).qty
    b.execute(Order("BTCUSDT", "sell", "o2", fraction=0.25))
    with session_scope() as s:
        p = s.scalar(select(Position))
        assert p.qty == pytest.approx(q0 * 0.75) and p.cost_eur == pytest.approx(100.1 * 0.75)


def test_forex_le_gain_n_est_pas_nul_en_base_euro(seeded):
    """Acheter EUR/USD puis voir l'euro monter de 2 % doit rapporter environ 2 % (en dollars convertis)."""
    relax()
    b, y = Broker(seeded), seeded.providers["yahoo"]
    y.frames[("EURUSD=X", "1d")] = y.frame("EURUSD=X", "1d") * (1.10 / y.frame("EURUSD=X", "1d")["close"].iloc[-1])
    b.execute(buy("EURUSD=X", 200, stop_loss=1.07))
    _, v0 = port()
    y.prices["EURUSD=X"] = 1.10 * 1.02
    seeded._quotes.clear(); seeded._fx.clear()
    b.refresh_positions()
    _, v1 = port()
    assert v1.equity - v0.equity == pytest.approx(200 * 0.02 / 1.02, rel=0.02)


def test_pence_britanniques(seeded):
    assert seeded.fx_to_eur("GBp") == pytest.approx(1 / 0.85 / 100)


def test_meme_identifiant_meme_ordre(seeded):
    b = Broker(seeded)
    s = stop_for(seeded, "BTCUSDT")
    assert b.execute(buy(stop_loss=s)).id == b.execute(buy(stop_loss=s)).id
    with session_scope() as x:
        assert len(list(x.scalars(select(Trade)))) == 1


def test_ordres_simultanes_sans_depense_excessive(seeded):
    """Vingt ordres en parallèle, dont des doublons : jamais de trésorerie négative ni de double exécution."""
    relax(max_positions=30)
    syms = [f"{x}USDT" for x in ("BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "ADA", "AVAX", "LINK", "DOT")]
    b = Broker(seeded)
    for s_ in syms:
        seeded.get_candles(s_, "4h", "binance")
    errs = []

    def go(sym):
        try:
            b.execute(buy(sym, 300, f"id-{sym}", stop_loss=stop_for(seeded, sym)))
        except OrderError as e:
            errs.append(str(e))
        except Exception as e:  # noqa: BLE001
            errs.append("INATTENDU " + repr(e))
    ts = [threading.Thread(target=contextvars.copy_context().run, args=(go, s_)) for s_ in syms * 2]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not [e for e in errs if e.startswith("INATTENDU")], errs
    with session_scope() as s:
        trades = list(s.scalars(select(Trade)))
        pf = s.get(Portfolio, 1)
        assert len(trades) == 3 and pf.cash >= 0
        assert pf.cash == pytest.approx(1000 - sum(t.notional_eur + t.fee_eur for t in trades))


# --- Cohabitation manuel / automatique ------------------------------------------
def test_l_ia_ne_touche_pas_aux_positions_manuelles(seeded):
    b = Broker(seeded)
    with session_scope() as s:
        get_portfolio(s).ai_enabled = True
    b.execute(buy(stop_loss=stop_for(seeded, "BTCUSDT")))
    for side in ("buy", "sell"):
        with pytest.raises(OrderError, match="manuellement"):
            b.execute(Order("BTCUSDT", side, f"auto-{side}", "auto", amount_eur=50))


def test_ia_suspendue_aucun_achat(seeded):
    with pytest.raises(OrderError, match="suspendue"):
        Broker(seeded).execute(buy(origin="auto", stop_loss=stop_for(seeded, "BTCUSDT")))
    with session_scope() as s:
        d = s.scalar(select(Decision))
        assert d.outcome == "rejected" and any(c["name"] == "IA active" and not c["ok"] for c in d.checks)
        assert s.scalar(select(Trade)) is None


def test_indice_non_achetable(seeded):
    with pytest.raises(OrderError, match="ETF"):
        Broker(seeded).execute(buy("^FCHI"))


def test_marche_ferme_et_prix_perime(seeded):
    y = seeded.providers["yahoo"]
    y.quote_kw["AAPL"] = {"market_open": False}
    with pytest.raises(OrderError, match="Marché fermé"):
        Broker(seeded).execute(buy("AAPL"))
    y.quote_kw["MSFT"] = {"as_of": utcnow() - timedelta(hours=3), "market_open": None}
    with pytest.raises(OrderError, match="vieux"):
        Broker(seeded).execute(buy("MSFT"))


def test_donnees_indisponibles_aucun_ordre(seeded):
    for p in seeded.providers.values():
        p.error = DataError("panne")
    with pytest.raises(OrderError, match="indisponible"):
        Broker(seeded).execute(buy())


# --- Stops et reprise ------------------------------------------------------------
def minute_bars(start, rows):
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], dtype=float).assign(volume=1.0).set_index(
        pd.date_range(pd.Timestamp(start).ceil("min"), periods=len(rows), freq="min", tz=None))


def test_stop_rejoue_apres_une_coupure(seeded):
    """Le cours passe sous le stop puis remonte pendant que tout est éteint : la vente doit quand même avoir lieu, au bon prix."""
    b, p = Broker(seeded), seeded.providers["binance"]
    price = p.price("BTCUSDT")
    stop = price * 0.96
    b.execute(buy(stop_loss=stop, take_profit=price * 1.2))
    since = utcnow() - timedelta(hours=5)
    with session_scope() as s:
        pos = s.scalar(select(Position))
        pos.opened_at = pos.protected_until = since
    ok = [price, price * 1.01, price * 0.99, price]
    p.frames[("BTCUSDT", "1m")] = minute_bars(since, [ok, ok, [price, price, price * 0.95, price], ok, [price, price * 1.3, price, price]])
    r = b.refresh_positions()
    assert r["closed"] == ["BTCUSDT"]
    with session_scope() as s:
        t = s.scalar(select(Trade).where(Trade.side == "sell"))
        assert t.origin == "stop_loss" and t.ref_price == pytest.approx(stop) and "interruption" in t.reason
        assert t.executed_at < utcnow() - timedelta(hours=4)
        assert s.scalar(select(Position)) is None
    assert b.refresh_positions()["closed"] == []


def test_objectif_et_seuils_avant_l_achat_ignores(seeded):
    b, p = Broker(seeded), seeded.providers["binance"]
    price = p.price("ETHUSDT")
    b.execute(buy("ETHUSDT", stop_loss=price * 0.96, take_profit=price * 1.05))
    old = minute_bars(utcnow() - timedelta(minutes=30), [[price, price, price * 0.5, price]] * 20)
    p.frames[("ETHUSDT", "1m")] = old  # chute antérieure à l'achat
    assert b.refresh_positions()["closed"] == []
    seeded._quotes.clear()
    p.prices["ETHUSDT"] = price * 1.06
    assert b.refresh_positions()["closed"] == ["ETHUSDT"]
    with session_scope() as s:
        assert s.scalar(select(Trade).where(Trade.side == "sell")).origin == "take_profit"


def test_premier_seuil_touche():
    d = minute_bars("2024-01-01", [[100, 120, 80, 100]])
    assert first_touch(d, 90, 110)[0] == "stop_loss"
    assert first_touch(minute_bars("2024-01-01", [[85, 88, 84, 86]]), 90, None)[1] == 85


# --- Risk Manager ------------------------------------------------------------------
NOW = utcnow()
BASE = OrderFacts(symbol="X", market="crypto", side="buy", origin="auto", amount_eur=100, price=100, fx=1, stop_loss=95, now=NOW,
                  quote=Quote("X", 100, "EUR", NOW, NOW, "binance", True, None, True), last_close=100, atr=2, last_bar_ok=True, turnover_eur=1e8, cash=1000, equity=1000)


def failing(**kw):
    d = RiskManager(RiskLimits(), Fee()).evaluate(replace(BASE, **kw))
    assert d.approved == (not any(not c.ok for c in d.checks))
    return {c.name for c in d.checks if not c.ok}


def test_ordre_sain_accepte():
    assert failing() == set()


@pytest.mark.parametrize("kw,name", [
    ({"halted": True}, "Coupe-circuit"), ({"ai_enabled": False}, "IA active"), ({"data_suspended": True}, "Qualité des données"),
    ({"last_close": None}, "Historique"), ({"last_bar_ok": False}, "Historique"), ({"last_close": 60}, "Anomalie de prix"), ({"amount_eur": 5}, "Montant minimal"),
    ({"cash": 50}, "Liquidités"), ({"n_positions": 8}, "Nombre de positions"), ({"amount_eur": 250, "stop_loss": 99}, "Taille de la position"), ({"exposure": 750}, "Exposition totale"),
    ({"stop_loss": 80}, "Risque de la position"), ({"stop_loss": 101}, "Risque de la position"), ({"day_return": -0.04}, "Perte du jour"), ({"drawdown": -0.2}, "Perte maximale"),
    ({"turnover_eur": None}, "Liquidité du marché"), ({"turnover_eur": 1000}, "Liquidité du marché"), ({"correlations": {"Y": 0.95}}, "Corrélation"),
    ({"minutes_since_last": 5}, "Ordres répétés"), ({"trades_today": 20}, "Ordres du jour")])
def test_chaque_controle_refuse(kw, name):
    assert name in failing(**kw)


def test_frais_excessifs():
    d = RiskManager(RiskLimits(), Fee(rate=0.001, minimum=5)).evaluate(BASE)
    assert "Frais" in {c.name for c in d.checks if not c.ok}


def test_vente_possible_malgre_le_coupe_circuit():
    assert failing(side="sell", holds=True, halted=True, data_suspended=True, ai_enabled=False, drawdown=-0.5) == set()


def test_taille_respecte_toujours_les_limites():
    l, f = RiskLimits(), Fee()
    for eq, cash, exp, stop in ((1000, 1000, 0, 95), (1000, 300, 700, 99), (500, 20, 480, 90), (1000, 1000, 0, 99.9)):
        a = position_size(eq, cash, exp, 100, stop, l, f)
        if exp > eq * l.max_exposure:
            assert a == 0  # plus de place : aucun achat
            continue
        d = RiskManager(l, f).evaluate(replace(BASE, amount_eur=a, stop_loss=stop, cash=cash, equity=eq, exposure=exp))
        assert {c.name for c in d.checks if not c.ok} <= {"Montant minimal"}


def test_un_seul_chemin_vers_un_courtier():
    """Garde-fou : le seul accès à un vrai courtier est app/courtier, et le moteur virtuel ne l'appelle jamais."""
    from pathlib import Path
    files = {p.as_posix(): p.read_text().lower() for p in Path(__file__).parent.parent.joinpath("app").rglob("*.py")}
    src = "\n".join(files.values())
    assert [p for p, t in files.items() if "trading212.com" in t or "/equity/orders/market" in t] == [p for p in files if p.endswith("courtier/t212.py")]
    assert not [p for p, t in files.items() if ("/trading/" in p or "/brain/" in p) and "courtier import" in t]
    for word in ("/api/v3/order", "api.binance.com", "addorder", "/0/private", "x-mbx-apikey", "alpaca", "ib_insync", "ccxt", "metatrader"):
        assert word not in src, word


def test_reprise_manuelle(seeded):
    b = Broker(seeded)
    b.execute(buy(stop_loss=stop_for(seeded, "BTCUSDT")))
    b.update_protection("BTCUSDT", stop_for(seeded, "BTCUSDT", 0.1), None, "auto")
    with session_scope() as s:
        p = s.scalar(select(Position))
        assert p.managed_by == "auto" and p.take_profit is None
        assert s.get(Asset, "BTCUSDT")
    with pytest.raises(OrderError):
        b.update_protection("BTCUSDT", 1e9, None, None)


@pytest.mark.parametrize("ratio,closed", [(4.0, False), (1.0, True)])
def test_division_d_actions(seeded, ratio, closed):
    """Cours divisé par quatre : simple division (position corrigée) ou vrai krach (stop exécuté)."""
    b, y = Broker(seeded), seeded.providers["yahoo"]
    price = y.price("AAPL")
    b.execute(buy("AAPL", stop_loss=price * 0.95))
    _, v0 = port()
    y.split_ratio = lambda sym, since: ratio
    y.prices["AAPL"] = price / 4
    y.quote_kw["AAPL"] = {"as_of": utcnow() + timedelta(seconds=1)}
    seeded._quotes.clear()
    r = b.refresh_positions()
    assert (r["closed"] == ["AAPL"]) == closed, r
    _, v1 = port()
    if closed:
        assert v1.equity < v0.equity - 70
    else:
        with session_scope() as s:
            p = s.scalar(select(Position))
            assert p.stop_loss == pytest.approx(price * 0.95 / 4) and v1.equity == pytest.approx(v0.equity)
