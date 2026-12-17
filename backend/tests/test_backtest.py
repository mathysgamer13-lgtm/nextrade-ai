import numpy as np
import pandas as pd
import pytest

from app.app_settings import Fee
from app.backtest.engine import buy_and_hold, max_drawdown, run_strategy, simulate, trade_stats
from app.backtest.lab import run_lab
from app.brain import indicators as ind
from app.brain.strategies import STRATEGIES, grid, positions, validate_params

from .fakes import walk


def bars(rows):
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], dtype=float).assign(volume=1.0).set_index(
        pd.date_range("2024-01-01", periods=len(rows), freq="D", tz="UTC"))


def sim(rows, target, stop=1, take=0, fee=0, slip=0, atr=10):
    d = bars(rows)
    return simulate(d, np.array(target), np.full(len(d), float(atr)), np.array(["range"] * len(d)), stop_atr=stop, take_atr=take, fee=fee, slippage=slip)


@pytest.mark.parametrize("key", STRATEGIES)
def test_aucune_strategie_ne_regarde_le_futur(key):
    """Ajouter des bougies futures ne doit modifier aucun signal passé."""
    df = walk("LOOK", "1d", 900)
    full = positions(key, df, STRATEGIES[key].defaults)
    for cut in (400, 555, 731):
        assert np.array_equal(positions(key, df.iloc[:cut], STRATEGIES[key].defaults), full[:cut])


def test_aucun_indicateur_ne_regarde_le_futur():
    df = walk("LOOK2", "1d", 800)
    full = ind.features(df)
    part = ind.features(df.iloc[:500])
    pd.testing.assert_frame_equal(part, full.iloc[:500])


def test_execution_a_l_ouverture_suivante():
    r = sim([[100, 101, 99, 100], [110, 112, 109, 111], [120, 121, 119, 120], [130, 131, 129, 130]], [1, 1, 0, 0])
    t = r.trades[0]
    assert (t.entry_i, t.entry, t.exit_i, t.exit) == (1, 110, 3, 130)  # signal en 0 -> achat à l'ouverture de 1


def test_stop_et_saut_de_cours():
    r = sim([[100, 100, 100, 100], [100, 101, 99, 100], [80, 82, 79, 81], [80, 80, 80, 80]], [1, 1, 1, 1])
    assert r.trades[0].exit == 80 and r.trades[0].reason == "stop"  # stop à 90, mais ouverture à 80


def test_stop_prioritaire_sur_objectif():
    r = sim([[100, 100, 100, 100], [100, 125, 85, 110], [110, 110, 110, 110]], [1, 1, 1], stop=1, take=2)
    assert r.trades[0].reason == "stop" and r.trades[0].exit == 90


def test_pas_de_rachat_immediat_apres_stop():
    r = sim([[100, 100, 100, 100], [100, 100, 80, 85], [85, 90, 84, 88], [88, 90, 86, 89], [89, 90, 88, 89]], [1, 1, 1, 1, 1])
    assert len(r.trades) == 1 and not r.open_trade


def test_frais_et_slippage_exacts():
    r = sim([[100] * 4] * 4, [1, 0, 0, 0], fee=0.01, slip=0.02, atr=50)
    assert r.trades[0].ret == pytest.approx(0.99 * 98 / 102 * 0.99 - 1)
    assert r.equity[-1] == pytest.approx(1 + r.trades[0].ret)


def test_capital_coherent_avec_les_trades():
    df = walk("COH", "1d", 1200, drift=0.001)
    for k, s in STRATEGIES.items():
        r = run_strategy(df, k, s.defaults, fee=0.001, slippage=0.0005)
        if not r.open_trade:
            assert r.equity[-1] == pytest.approx(np.prod([1 + t.ret for t in r.trades]))


def test_mesures():
    assert max_drawdown(np.array([1, 2, 1, 3, 1.5])) == -0.5
    st = trade_stats([0.1, -0.05, 0.1])
    assert st["win_rate"] == pytest.approx(2 / 3) and st["profit_factor"] == pytest.approx(4)
    assert trade_stats([])["profit_factor"] is None
    assert trade_stats([0.1, 0.2])["profit_factor"] is None  # aucune perte : rapport non défini, jamais « infini »


def test_buy_and_hold():
    d = bars([[100, 100, 100, 100], [100, 120, 100, 120], [120, 150, 120, 150]])
    assert buy_and_hold(d, 0, 0, 0, 1000).equity[-1] == pytest.approx(1500)


def test_laboratoire():
    df = walk("LAB", "1d", 1400)
    items = [{"strategy": k, "params": s.defaults} for k, s in STRATEGIES.items()]
    out = run_lab(df, items, Fee(), df.index[500].to_pydatetime(), None, 1000)
    assert len(out["results"]) == 5
    starts = {r["metrics"]["from"] for r in out["results"]} | {out["benchmark"]["metrics"]["from"]}
    assert len(starts) == 1  # toutes les stratégies et la référence partagent la même période
    with pytest.raises(ValueError, match="insuffisant"):
        run_lab(df.tail(50), items, Fee(), None, None, 1000)


def test_parametres_bornes():
    assert validate_params("trend", {"channel": 30})["channel"] == 30
    for bad in ({"channel": 9999}, {"inconnu": 1}, {"channel": float("nan")}, {"channel": True}):
        with pytest.raises(ValueError):
            validate_params("trend", bad)
    with pytest.raises(ValueError):
        validate_params("ma_cross", {"fast": 80, "slow": 50})
    for k in STRATEGIES:
        for p in grid(k):
            validate_params(k, p)


def test_indicateurs_valeurs_connues():
    x = pd.Series(np.arange(1, 60, dtype=float))
    assert ind.rsi(x).iloc[-1] == 100 and ind.sma(x, 3).iloc[-1] == 58
    assert ind.rsi(pd.Series([5.0] * 40)).iloc[-1] == 50
    assert ind.volume_ratio(pd.Series([0.0] * 40)).isna().all()
