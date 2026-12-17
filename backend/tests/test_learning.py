import numpy as np
import pandas as pd
import pytest
from sqlalchemy import select

from app.brain import indicators as ind
from app.brain import learning as L
from app.brain import models as M
from app.brain.versions import Evidence, activate, active_versions, clustered_stats, evidence
from app.db import session_scope, utcnow
from app.models import MemoryEvent, ModelVersion, Prediction, StrategyStat, StrategyVersion

from .fakes import walk

quiet = lambda *a, **k: None  # noqa: E731


def make(n=8, bars=1400, planted=False, seed=0):
    out = []
    for i in range(n):
        df = walk(f"S{seed}{i}", "1d", bars, drift=0.0)
        if planted:  # les rendements futurs dépendent de l'élan récent : un signal réel, donc apprenable
            rng = np.random.default_rng(i)
            r = np.zeros(bars)
            for t in range(21, bars):
                r[t] = 0.004 * np.sign(r[t - 20:t].sum() + 1e-9) + rng.normal(0, 0.008)
            c = 100 * np.exp(np.cumsum(r))
            df["close"], df["open"] = c, np.r_[c[0], c[:-1]]
            df["high"], df["low"] = df[["open", "close"]].max(axis=1) * 1.002, df[["open", "close"]].min(axis=1) * 0.998
        out.append(L.Series(f"S{i}", "stock", df, ind.features(df), 0.001, 0.0005))
    return out


def test_bruit_pur_aucun_modele_active():
    with session_scope() as s:
        r = L.learn_model(s, "classic", make(), quiet)
        assert "refusé" in r["outcome"], r
        row = s.scalar(select(ModelVersion))
        assert row.status == "rejected" and row.blob is None


def test_signal_reel_modele_active_puis_utilise():
    with session_scope() as s:
        r = L.learn_model(s, "classic", make(planted=True), quiet)
        assert "activé" in r["outcome"], r
    with session_scope() as s:
        info, model = M.active_model(s, "classic")
        p = model.predict_proba(M.model_matrix(make(1, planted=True)[0].f.tail(1)))[0, 1]
        assert info["version"] == 1 and 0 <= p <= 1


def test_modele_altere_ignore():
    with session_scope() as s:
        L.learn_model(s, "classic", make(planted=True), quiet)
        row = s.scalar(select(ModelVersion))
        row.blob = row.blob[:-1] + bytes([row.blob[-1] ^ 1])
    M._cache.clear()
    with session_scope() as s:
        assert M.active_model(s, "classic")[1] is None


def test_embargo_et_absence_de_chevauchement():
    data = L.build_dataset(make(3), "classic")
    emb = pd.Timedelta(days=15)
    n = 0
    for tr, te in L.purged_folds(data["t"], emb):
        assert data["t"].iloc[tr].max() < data["t"].iloc[te].min() - emb
        n += 1
    assert n == 3


def test_cible_calculee_apres_execution():
    x = make(1)[0]
    d = L.build_dataset([x], "classic", stride=1)
    i = x.df.index.get_loc(d["t"].iloc[0])
    want = x.df["close"].iloc[i + 10] / x.df["open"].iloc[i + 1] - 1 - 2 * 0.0015
    assert d["fwd"].iloc[0] == pytest.approx(want)


def test_strategies_sur_du_bruit():
    """Sur des cours aléatoires, la validation doit refuser presque tous les candidats."""
    with session_scope() as s:
        r = L.learn_strategies(s, "classic", make(12), quiet)
        assert sum("activée" in x["outcome"] for x in r.values()) <= 1, r
        assert s.scalar(select(StrategyStat).where(StrategyStat.regime == "all"))


GOOD = {"trades": 60, "expectancy": 0.01, "profit_factor": 1.5, "t_stat": 2.0, "excess_t": 2.0, "max_drawdown": -0.1}
ACT = {"trades": 50, "expectancy": 0.004, "profit_factor": 1.1, "t_stat": 0.8, "max_drawdown": -0.1}


@pytest.mark.parametrize("change,ok", [({}, True), ({"trades": 12}, False), ({"expectancy": -0.01}, False), ({"profit_factor": 1.0}, False), ({"excess_t": 1.2}, False),
                                       ({"expectancy": 0.004}, False), ({"max_drawdown": -0.3}, False)])
def test_regle_de_promotion(change, ok):
    assert L.verdict(GOOD | change, ACT)[0] is ok


@pytest.mark.parametrize("exp_new,exp_old,n,rollback", [(-0.01, 0.002, 20, True), (-0.01, -0.02, 20, False), (0.01, 0.02, 20, False), (-0.01, 0.002, 8, False)])
def test_retour_a_la_version_precedente(monkeypatch, exp_new, exp_old, n, rollback):
    monkeypatch.setattr(L, "collect", lambda series, key, p, lo, hi: {"stats": {"trades": n, "expectancy": exp_new if p["channel"] == 33 else exp_old}})
    with session_scope() as s:
        old = active_versions(s, "classic")["trend"]
        new = StrategyVersion(strategy="trend", grp="classic", version=2, params={"channel": 33}, status="rejected")
        s.add(new); s.flush()
        activate(s, new, "essai")
        back = L._maybe_rollback(s, "classic", "trend", new, [], utcnow(), quiet)
        assert (back is old) == rollback and (old.status == "active") == rollback and (new.status == "active") != rollback
        if rollback:
            assert old.parent_id is None and s.scalar(select(MemoryEvent).where(MemoryEvent.detail.contains("Retour à la version précédente")))


def test_modele_degrade_remplace_par_le_precedent():
    with session_scope() as s:
        now = utcnow()
        from datetime import timedelta
        a = ModelVersion(grp="crypto", version=1, algo="x", status="retired", blob=b"1", horizon=12, base_rate=0.5, activated_at=now - timedelta(days=60))
        b = ModelVersion(grp="crypto", version=2, algo="x", status="active", blob=b"2", horizon=12, base_rate=0.5, activated_at=now - timedelta(days=40))
        s.add_all([a, b]); s.flush()
        rng = np.random.default_rng(0)
        for i in range(120):
            up = bool(rng.random() < 0.5)
            s.add(Prediction(symbol=f"X{i}", grp="crypto", source="model:2", model_id=b.id, bar_ts=now - timedelta(days=i % 30), interval="4h", horizon=12, predicted_up=True,
                             prob=0.2 if rng.random() < 0.8 and up else 0.8, base_rate=0.5, entry_price=1, resolved_at=now, outcome_up=up, outcome_return=0))
        s.flush()
        assert L.review_models(s, quiet)
        assert a.status == "active" and b.status == "retired"


def test_preuves_regroupees_par_semaine():
    t = [pd.Timestamp("2024-01-01", tz="UTC")] * 30
    assert clustered_stats([0.05] * 29 + [0.04], t)["t_stat"] == 0  # trente trades le même jour ne prouvent rien


def test_qualite_neutre_sans_preuve():
    assert evidence({}, "trend", "bull") == Evidence(0.5, 0, None, False)
    row = StrategyStat(strategy="trend", grp="classic", regime="all", trades=200, expectancy=-0.01, t_stat=-3, win_rate=0.3)
    assert evidence({("trend", "all"): row}, "trend", "bull").quality < 0.15


def test_marche_haussier_sans_talent():
    """Tout monte, au hasard autour d'une forte pente : gagner de l'argent ne suffit pas pour être promu."""
    out = []
    for i in range(12):
        df = walk(f"HAUSSE{i}", "1d", 1400, drift=0.0012)
        out.append(L.Series(f"H{i}", "stock", df, ind.features(df), 0.001, 0.0005))
    with session_scope() as s:
        r = L.learn_strategies(s, "classic", out, quiet)
        assert sum("activée" in x["outcome"] for x in r.values()) <= 1, r
        assert any(x["test"]["expectancy"] > 0 and x["test"]["excess_t"] < 1.64 for x in r.values())


def test_alertes_envoyees_apres_enregistrement(monkeypatch):
    """L'alerte écrit aussi en base : elle doit partir hors de toute transaction ouverte."""
    from app.models import Notification
    from app.notify import notify
    monkeypatch.setattr(L, "load_series", lambda md, grp, limit: make(6))
    monkeypatch.setattr(L, "verdict", lambda a, b: (True, "forcé"))
    L.run_learning(None, notify)
    with session_scope() as s:
        assert s.scalar(select(Notification).where(Notification.kind == "strategy"))
