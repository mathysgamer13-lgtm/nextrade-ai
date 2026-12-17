"""Learning Engine : mesure, remet en cause et valide avant de changer quoi que ce soit.

Principes :
- découpage chronologique, avec une zone tampon (embargo) de la longueur de l'horizon de prédiction ;
- choix des réglages sur la partie ancienne, décision sur la partie récente jamais utilisée pour choisir ;
- promotion uniquement si la nouvelle version bat l'actuelle ET une référence naïve, frais compris ;
- retour automatique à la version précédente lorsque les résultats observés se dégradent.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import timedelta

import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..app_settings import Fees, load as load_setting
from ..backtest.engine import max_drawdown, run_strategy, warmup
from ..backtest.lab import np_safe
from ..config import get_settings
from ..data.base import DataError
from ..data.service import MarketData, analysis_interval, group_of
from ..db import session_scope, utcnow
from ..models import Asset, ModelVersion, Prediction, StrategyStat, StrategyVersion
from ..tenant import OWNER_ID, acting
from . import indicators as ind
from . import models as mstore
from .experience import hypotheses
from .memory import remember
from .strategies import STRATEGIES, grid
from .versions import GROUPS, activate, active_versions, clustered_stats, next_version

log = logging.getLogger("nextrade.learning")
TEST_SHARE = 0.30
MIN_TEST_TRADES = 30
MIN_T = 1.64  # seuil unilatéral de 5 %


@dataclass
class Series:
    symbol: str
    market: str
    df: pd.DataFrame
    f: pd.DataFrame
    fee: float
    slippage: float


def load_series(md: MarketData, grp: str, limit: int = 60) -> list[Series]:
    with session_scope() as s:
        q = select(Asset).where(Asset.active, Asset.tradable).order_by(Asset.turnover_eur.desc().nulls_last())
        assets = [a for a in s.scalars(q) if group_of(a.market) == grp]
        with acting(OWNER_ID):
            fees: Fees = load_setting(s, "fees")
    # Mélange des marchés, sinon les actions les plus liquides occuperaient toute la sélection.
    buckets: dict[str, list[Asset]] = {}
    for a in assets:
        buckets.setdefault(a.market, []).append(a)
    picked: list[Asset] = []
    while len(picked) < limit and any(buckets.values()):
        for b in buckets.values():
            if b and len(picked) < limit:
                picked.append(b.pop(0))
    out = []
    for a in picked:
        try:
            df, _ = md.get_candles(a.symbol, analysis_interval(a.market), a.provider, 2200 if grp == "crypto" else 1500)
        except DataError as e:
            log.info("%s ignoré : %s", a.symbol, e)
            continue
        if len(df) >= 500:
            fee = fees.get(a.market)
            out.append(Series(a.symbol, a.market, df, ind.features(df), fee.rate, fee.slippage))
    return out


# --- Stratégies --------------------------------------------------------------
def collect(series: list[Series], key: str, params: dict, lo: pd.Timestamp, hi: pd.Timestamp) -> dict:
    """Trades entrés dans [lo, hi[, chaque actif étant simulé à partir de lo avec des indicateurs déjà chauds."""
    rets, extra, entries, regimes, dds = [], [], [], [], []
    for x in series:
        i0 = max(int(x.df.index.searchsorted(lo)), warmup(params))
        i1 = int(x.df.index.searchsorted(hi))
        if i1 - i0 < 40:
            continue
        r = run_strategy(x.df.iloc[:i1], key, params, fee=x.fee, slippage=x.slippage, f=x.f.iloc[:i1], start=i0)
        close = np.log(x.df["close"].to_numpy(float)[i0:i1])
        drift = (close[-1] - close[0]) / (len(close) - 1)
        for t in r.trades:
            rets.append(t.ret)
            # Part due au talent : ce que le trade rapporte de plus que la simple détention de l'actif pendant la même durée.
            extra.append(t.ret - math.expm1(drift * (t.exit_i - t.entry_i + 1)))
            entries.append(x.df.index[t.entry_i])
            regimes.append(t.regime)
        dds.append(max_drawdown(r.equity[i0:]))
    skill = clustered_stats(extra, entries)
    return {"stats": clustered_stats(rets, entries) | {"max_drawdown": float(np.mean(dds)) if dds else 0.0, "excess": skill["expectancy"], "excess_t": skill["t_stat"]},
            "rets": rets, "extra": extra, "entries": entries, "regimes": regimes}


def verdict(cand: dict, active: dict) -> tuple[bool, str]:
    """Règle de promotion, sur des données que la recherche de réglages n'a jamais vues."""
    if cand["trades"] < MIN_TEST_TRADES:
        return False, f"{cand['trades']} trades de contrôle seulement, {MIN_TEST_TRADES} exigés"
    if cand["expectancy"] <= 0:
        return False, f"perte moyenne de {cand['expectancy'] * 100:.2f} % par trade après frais"
    if (cand["profit_factor"] or 0) < 1.05:
        return False, f"profit factor de {cand['profit_factor'] or 0:.2f}, 1,05 exigé"
    if cand["excess_t"] < MIN_T:
        # Sans ce contrôle, n'importe quelle stratégie acheteuse semblerait bonne dans un marché qui monte.
        return False, f"pas d'avantage démontré sur la simple détention de l'actif (t = {cand['excess_t']:.2f}, {MIN_T} exigé)"
    if active["trades"] >= 10 and cand["expectancy"] <= active["expectancy"] * 1.05 + 1e-5:
        return False, "pas meilleure que la version actuelle"
    if active["trades"] >= 10 and cand["max_drawdown"] < active["max_drawdown"] * 1.25 - 0.01:
        return False, f"perte maximale trop lourde ({cand['max_drawdown'] * 100:.1f} % contre {active['max_drawdown'] * 100:.1f} %)"
    return True, "meilleure sur des données inédites, frais et risque compris"


def _short(st: dict) -> dict:
    return np_safe({k: st.get(k) for k in ("trades", "expectancy", "t_stat", "win_rate", "profit_factor", "max_drawdown", "excess", "excess_t")})


def learn_strategies(s: Session, grp: str, series: list[Series], notify) -> dict:
    t0 = min(x.df.index[0] for x in series)
    t1 = max(x.df.index[-1] for x in series)
    cut = t0 + (t1 - t0) * (1 - TEST_SHARE)
    gap = timedelta(days=3 if grp == "crypto" else 15)
    end = t1 + timedelta(days=1)
    versions = active_versions(s, grp)
    report = {}
    for key, st in STRATEGIES.items():
        act = versions[key]
        act = _maybe_rollback(s, grp, key, act, series, end, notify)
        params_act = {**st.defaults, **act.params}
        best, best_t = None, -math.inf
        hints = hypotheses(s, grp, key, params_act)
        trials = grid(key) + [h for h, _ in hints]
        for _, why_h in hints:
            remember(s, "learning", f"{st.name} : hypothèse tirée de l'expérience ({GROUPS[grp]})", why_h[0].upper() + why_h[1:] + ". Essayée sur l'historique pendant cette séance.")
        for p in trials:
            r = collect(series, key, p, t0, cut)["stats"]
            if r["trades"] >= 40 and r["t_stat"] > best_t:
                best, best_t = p, r["t_stat"]
        test_active = collect(series, key, params_act, cut + gap, end)
        outcome = "Réglages actuels conservés"
        if best and best != params_act:
            recent = s.scalars(select(StrategyVersion).where(StrategyVersion.strategy == key, StrategyVersion.grp == grp,
                                                             StrategyVersion.status == "rejected",
                                                             StrategyVersion.created_at > utcnow() - timedelta(days=45)))
            if any(v.params == best for v in recent):
                # Retester sans fin le même candidat finirait par le faire passer par chance.
                outcome = "Candidat déjà refusé il y a moins de 45 jours"
            else:
                test_new = collect(series, key, best, cut + gap, end)
                ok, why = verdict(test_new["stats"], test_active["stats"])
                v = StrategyVersion(strategy=key, grp=grp, version=next_version(s, key, grp), params=best, status="rejected", parent_id=act.id,
                                    note=why, metrics={"test": _short(test_new["stats"]), "active_test": _short(test_active["stats"]),
                                                       "trials": len(trials), "assets": len(series), "cut": cut.isoformat()})
                s.add(v)
                s.flush()
                if ok:
                    activate(s, v, f"Nouveaux réglages : {why}. {len(trials)} combinaisons essayées sur la période d'apprentissage.")
                    notify("strategy", f"Nouvelle version validée : {st.name}", f"{GROUPS[grp]} · {why}", "/strategies")
                    test_active, act = test_new, v
                    outcome = f"Version {v.version} activée"
                else:
                    outcome = f"Candidat refusé : {why}"
                    remember(s, "learning", f"{st.name} : candidat refusé ({GROUPS[grp]})", why, data={"params": best, "test": _short(test_new["stats"])})
        _store_stats(s, grp, key, test_active, cut + gap, t1)
        _detect_decay(s, grp, key, test_active)
        report[key] = {"outcome": outcome, "version": act.version, "test": _short(test_active["stats"])}
        s.commit()  # transactions courtes : le moteur continue de travailler pendant les calculs
    return report


def _store_stats(s: Session, grp: str, key: str, res: dict, start, end) -> None:
    s.execute(delete(StrategyStat).where(StrategyStat.strategy == key, StrategyStat.grp == grp))
    reg = np.array(res["regimes"])
    for name in ("all", *ind.REGIMES):
        pick = range(len(reg)) if name == "all" else np.flatnonzero(reg == name)
        st = clustered_stats([res["rets"][i] for i in pick], [res["entries"][i] for i in pick])
        if not st["trades"] and name != "all":
            continue
        skill = clustered_stats([res["extra"][i] for i in pick], [res["entries"][i] for i in pick])
        s.add(StrategyStat(strategy=key, grp=grp, regime=name, excess=skill["expectancy"], excess_t=skill["t_stat"], trades=st["trades"], expectancy=st["expectancy"], t_stat=st["t_stat"],
                           win_rate=st["win_rate"], profit_factor=np_safe(st["profit_factor"]),
                           max_drawdown=res["stats"]["max_drawdown"] if name == "all" else None,
                           period_start=start.to_pydatetime(), period_end=end.to_pydatetime()))


def _detect_decay(s: Session, grp: str, key: str, res: dict) -> None:
    """Compare la moitié récente de la période de contrôle à la première moitié."""
    if len(res["rets"]) < 40:
        return
    order = np.argsort([t.value for t in res["entries"]])
    r = np.array(res["rets"])[order]
    a, b = r[: len(r) // 2], r[len(r) // 2:]
    se = math.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b))
    if se > 0 and (b.mean() - a.mean()) / se < -1.64 and b.mean() < 0:
        remember(s, "learning", f"{STRATEGIES[key].name} devient moins performante ({GROUPS[grp]})",
                 f"Résultat moyen par trade passé de {a.mean() * 100:+.2f} % à {b.mean() * 100:+.2f} %. Son poids dans les décisions baisse.",
                 data={"strategy": key, "grp": grp})


def _maybe_rollback(s: Session, grp: str, key: str, act: StrategyVersion, series: list[Series], end, notify) -> StrategyVersion:
    parent = s.get(StrategyVersion, act.parent_id) if act.parent_id else None
    if not parent or not act.activated_at:
        return act
    since = pd.Timestamp(act.activated_at)
    d = STRATEGIES[key].defaults
    now_ = collect(series, key, {**d, **act.params}, since, end)["stats"]
    before = collect(series, key, {**d, **parent.params}, since, end)["stats"]
    if now_["trades"] >= 15 and now_["expectancy"] < 0 and now_["expectancy"] < before["expectancy"]:
        why = (f"Depuis son activation, la version {act.version} perd {now_['expectancy'] * 100:.2f} % par trade sur {now_['trades']} trades ; "
               f"la version {parent.version} aurait fait {before['expectancy'] * 100:+.2f} %.")
        act.note = (act.note + " | Retirée : " + why)[:2000]
        grand = parent.parent_id
        activate(s, parent, "Retour à la version précédente. " + why)
        parent.parent_id = grand  # évite un aller-retour sans fin entre deux versions
        notify("strategy", f"Retour en arrière : {STRATEGIES[key].name}", why, "/strategies")
        return parent
    return act


# --- Modèle prédictif --------------------------------------------------------
def build_dataset(series: list[Series], grp: str, stride: int = 3) -> pd.DataFrame:
    h = mstore.HORIZON[grp]
    parts = []
    for x in series:
        feats = mstore.model_matrix(x.f)
        entry = x.df["open"].shift(-1)  # on ne peut acheter qu'à la bougie suivante
        fwd = x.df["close"].shift(-h) / entry - 1 - 2 * (x.fee + x.slippage)
        d = feats.assign(fwd=fwd, t=x.df.index).iloc[210:]
        parts.append(d[d["fwd"].notna()].iloc[::stride])
    data = pd.concat(parts, ignore_index=True).sort_values("t", kind="stable").reset_index(drop=True)
    data["y"] = (data["fwd"] > 0).astype(int)
    return data


def candidates() -> dict:
    out = {
        "Régression logistique": lambda: make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True), StandardScaler(), LogisticRegression(alpha=20, max_iter=500)),
        "Gradient boosting": lambda: HistGradientBoostingClassifier(max_depth=3, learning_rate=0.04, max_iter=120, min_samples_leaf=200, l2_regularization=5, random_state=7),
        "Forêt aléatoire": lambda: make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True), RandomForestClassifier(
            n_estimators=120, max_depth=5, min_samples_leaf=150, max_features=0.4, n_jobs=1, random_state=7)),
    }
    if get_settings().enable_xgboost:
        try:
            from xgboost import XGBClassifier
            out["XGBoost"] = lambda: XGBClassifier(n_estimators=150, max_depth=3, learning_rate=0.04, subsample=0.7, colsample_bytree=0.7,
                                                   min_child_weight=100, reg_lambda=5, n_jobs=1, random_state=7)
        except ImportError:
            log.warning("ENABLE_XGBOOST est actif mais xgboost n'est pas installé")
    return out


def purged_folds(t: pd.Series, embargo: pd.Timedelta, k: int = 3):
    """Plis chronologiques croissants. L'embargo retire les exemples dont le résultat déborde sur le pli de contrôle."""
    edges = t.quantile(np.linspace(0.4, 1, k + 1), interpolation="nearest").to_numpy()
    for a, b in zip(edges[:-1], edges[1:]):
        train = np.flatnonzero(t < a - embargo)
        test = np.flatnonzero((t >= a) & (t <= b if b == edges[-1] else t < b))
        if len(train) and len(test):
            yield train, test


def _losses(y, p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def block_bootstrap_low(diff: pd.Series, t: pd.Series, block: int, n: int = 400, q: float = 0.05) -> float:
    """Borne basse du gain moyen, par blocs de dates : les exemples d'une même période se ressemblent."""
    by_t = diff.groupby(t.to_numpy()).mean().to_numpy()
    if len(by_t) < 2 * block:
        return -math.inf
    rng = np.random.default_rng(7)
    k = math.ceil(len(by_t) / block)
    starts = rng.integers(0, len(by_t) - block + 1, size=(n, k))
    means = [np.concatenate([by_t[i:i + block] for i in row]).mean() for row in starts]
    return float(np.quantile(means, q))


def evaluate(model, base: float, hold: pd.DataFrame, horizon: int, stride: int = 3) -> dict:
    y, p = hold["y"].to_numpy(), model.predict_proba(hold[mstore.FEATURES])[:, 1]
    gain = pd.Series(_losses(y, np.full(len(y), base)) - _losses(y, p))
    top = hold["fwd"][p >= np.quantile(p, 0.8)]
    return np_safe({
        "samples": len(y), "log_loss": log_loss(y, p, labels=[0, 1]), "baseline_log_loss": log_loss(y, np.full(len(y), base), labels=[0, 1]),
        "gain": float(gain.mean()), "gain_low": block_bootstrap_low(gain, hold["t"], max(2, horizon // stride + 1)),
        "brier": brier_score_loss(y, p), "auc": roc_auc_score(y, p) if 0 < y.mean() < 1 else None,
        "top_return": float(top.mean()), "all_return": float(hold["fwd"].mean()),
        "from": hold["t"].iloc[0].isoformat(), "to": hold["t"].iloc[-1].isoformat(),
    })


def model_verdict(m: dict, champ: dict | None) -> tuple[bool, str]:
    if m["samples"] < 500:
        return False, f"{m['samples']} exemples de contrôle seulement, 500 exigés"
    if m["gain_low"] is None or m["gain_low"] <= 0:
        return False, "ne prédit pas mieux qu'une simple moyenne historique, de façon démontrable"
    if (m["auc"] or 0) < 0.52:
        return False, f"capacité de classement insuffisante (AUC {m['auc'] or 0:.3f}, 0,52 exigé)"
    if m["top_return"] <= max(0.0, m["all_return"]):
        return False, "les actifs qu'il préfère ne rapportent pas davantage après frais"
    if champ and m["log_loss"] >= champ["log_loss"] - 1e-4:
        return False, "pas meilleur que le modèle actif"
    return True, "bat la moyenne historique et le modèle précédent sur des données inédites"


def learn_model(s: Session, grp: str, series: list[Series], notify) -> dict:
    h, stride = mstore.HORIZON[grp], 3
    data = build_dataset(series, grp, stride)
    if len(data) < 3000:
        return {"outcome": f"Apprentissage reporté : {len(data)} exemples, 3 000 nécessaires"}
    step = pd.Timedelta(hours=4) if grp == "crypto" else pd.Timedelta(days=1.5)  # 1,5 : compense les jours non cotés
    embargo = step * (h + 1)
    cut = data["t"].quantile(0.8, interpolation="nearest")
    dev, hold = data[data["t"] < cut - embargo].reset_index(drop=True), data[data["t"] >= cut].reset_index(drop=True)
    scores = {}
    for name, make in candidates().items():
        ls = []
        for tr, te in purged_folds(dev["t"], embargo):
            if dev["y"].iloc[tr].nunique() < 2:
                continue
            m = make().fit(dev[mstore.FEATURES].iloc[tr], dev["y"].iloc[tr])
            b = float(dev["y"].iloc[tr].mean())
            p = m.predict_proba(dev[mstore.FEATURES].iloc[te])[:, 1]
            y = dev["y"].iloc[te].to_numpy()
            ls.append(float((_losses(y, np.full(len(y), b)) - _losses(y, p)).mean()))
        if ls:
            scores[name] = float(np.mean(ls))
    if not scores:
        return {"outcome": "Apprentissage impossible : une seule classe dans les données"}
    algo = max(scores, key=scores.get)
    base = float(dev["y"].mean())
    model = candidates()[algo]().fit(dev[mstore.FEATURES], dev["y"])
    metrics = evaluate(model, base, hold, h, stride)
    metrics["cv_gain"] = scores
    metrics["train_samples"], metrics["assets"] = len(dev), len(series)

    champ_row = s.scalar(select(ModelVersion).where(ModelVersion.grp == grp, ModelVersion.status == "active"))
    champ = None
    if champ_row:
        try:
            champ = evaluate(mstore.load(champ_row), champ_row.base_rate, hold, h, stride)
        except Exception as e:
            remember(s, "error", f"Modèle actif illisible ({GROUPS[grp]})", str(e))
            champ_row.status, champ_row.retired_at, champ_row.note = "retired", utcnow(), f"Illisible : {e}"
    ok, why = model_verdict(metrics, champ)
    blob, sig = mstore.dump(model) if ok else (None, "")
    n = (s.scalar(select(func.max(ModelVersion.version)).where(ModelVersion.grp == grp)) or 0) + 1
    row = ModelVersion(grp=grp, version=n, algo=algo, status="active" if ok else "rejected", blob=blob, signature=sig, sklearn_version=sklearn.__version__,
                       horizon=h, base_rate=base, train_start=dev["t"].iloc[0].to_pydatetime(), train_end=dev["t"].iloc[-1].to_pydatetime(),
                       metrics=metrics, note=why, activated_at=utcnow() if ok else None)
    if ok and champ_row and champ_row.status == "active":
        champ_row.status, champ_row.retired_at = "retired", utcnow()
    s.add(row)
    s.flush()
    title = f"Modèle {n} ({GROUPS[grp]}) : {'activé' if ok else 'refusé'}"
    remember(s, "learning", title, f"{algo} : {why}.", data={"metrics": metrics})
    if ok:
        notify("strategy", title, f"{algo} : {why}", "/brain")
    # Les trois derniers modèles ayant servi restent disponibles pour un retour en arrière.
    keep = list(s.scalars(select(ModelVersion.id).where(ModelVersion.grp == grp, ModelVersion.activated_at.is_not(None)).order_by(ModelVersion.activated_at.desc()).limit(4)))
    for old in s.scalars(select(ModelVersion).where(ModelVersion.grp == grp, ModelVersion.blob.is_not(None), ModelVersion.id.not_in(keep))):
        old.blob = None
    return {"outcome": title, "why": why, "algo": algo, "metrics": metrics}


def review_models(s: Session, notify) -> list[str]:
    """Compare les prédictions réelles du modèle actif à la référence naïve ; revient en arrière si elles sont pires."""
    out = []
    for row in list(s.scalars(select(ModelVersion).where(ModelVersion.status == "active"))):
        preds = list(s.scalars(select(Prediction).where(Prediction.model_id == row.id, Prediction.resolved_at.is_not(None),
                                                        Prediction.created_at > row.activated_at).order_by(Prediction.id.desc()).limit(600)))
        if len(preds) < 80:
            continue
        y = np.array([p.outcome_up for p in preds], float)
        worse = _losses(y, np.array([p.prob for p in preds])) - _losses(y, np.array([p.base_rate for p in preds]))
        by_day = pd.Series(worse).groupby([p.bar_ts.date() for p in preds]).mean()
        if len(by_day) < 8 or by_day.std() == 0:
            continue
        t = by_day.mean() / by_day.std() * math.sqrt(len(by_day))
        if t <= 1.64:
            continue
        why = f"Sur {len(preds)} prédictions vérifiées, il fait moins bien qu'une simple moyenne historique (t = {t:.1f})."
        row.status, row.retired_at, row.note = "retired", utcnow(), "Dégradé. " + why
        prev = s.scalar(select(ModelVersion).where(ModelVersion.grp == row.grp, ModelVersion.status == "retired", ModelVersion.blob.is_not(None),
                                                   ModelVersion.id != row.id, ~ModelVersion.note.startswith("Dégradé")).order_by(ModelVersion.activated_at.desc()))
        if prev:
            prev.status, prev.activated_at, prev.retired_at = "active", utcnow(), None
        title = f"Modèle {row.version} retiré ({GROUPS[row.grp]})"
        detail = why + (f" Retour au modèle {prev.version}." if prev else " Aucun modèle précédent valable : décisions sans modèle.")
        remember(s, "learning", title, detail)
        notify("strategy", title, detail, "/brain")
        out.append(title)
    return out


def run_learning(md: MarketData, notify, limit: int = 60) -> dict:
    report = {}
    waiting: list[tuple] = []
    queue = lambda *a: waiting.append(a)  # noqa: E731

    def flush():
        """Les alertes partent après l'enregistrement : une annonce ne peut pas précéder un échec."""
        while waiting:
            notify(*waiting.pop(0))

    with session_scope() as s:
        review_models(s, queue)
    flush()
    for grp in GROUPS:
        series = load_series(md, grp, limit)
        if len(series) < 5:
            report[grp] = {"outcome": f"Reporté : {len(series)} historiques exploitables, 5 nécessaires"}
            with session_scope() as s:
                remember(s, "learning", f"Apprentissage reporté ({GROUPS[grp]})", report[grp]["outcome"])
            continue
        with session_scope() as s:
            report[grp] = {"assets": len(series), "strategies": learn_strategies(s, grp, series, queue)}
        flush()
        with session_scope() as s:
            report[grp]["model"] = learn_model(s, grp, series, queue)
        flush()
        with session_scope() as s:
            r = report[grp]
            done = sum("activée" in x["outcome"] for x in r["strategies"].values())
            remember(s, "learning", f"Séance d'apprentissage terminée ({GROUPS[grp]})",
                     f"{len(series)} actifs étudiés, {done} stratégie(s) mise(s) à jour. {r['model']['outcome']}.", data=np_safe(r))
    return report
