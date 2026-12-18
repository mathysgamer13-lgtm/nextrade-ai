"""Un cycle complet du moteur. Chaque étape est rejouable : une coupure à n'importe quel moment est sans conséquence."""
from __future__ import annotations

import logging
import time
import traceback
from datetime import datetime, timedelta
from typing import Callable

import pandas as pd
from sqlalchemy import and_, delete, func, or_, select

from ..abonnement import active
from ..app_settings import load
from ..brain.market import Context, Result, asset_result, latest_analyses, load_context, store
from ..brain.memory import remember
from ..brain.models import HORIZON
from ..config import get_settings
from ..data.base import INTERVAL_SECONDS, DataError, NotFound
from ..data.service import MarketData, analysis_interval, get_market_data, group_of
from ..data.yahoo import UNCLEAR
from ..data.universe import discover, seed
from ..db import session_scope, utcnow
from ..models import (Analysis, Asset, AuditLog, BrokerAccount, Backtest, CandleCache, ChatMessage, Decision, EngineRun, EquitySnapshot, Favorite, MemoryEvent, Notification, Portfolio, Position,
                      Prediction, ScheduledJob, User)
from ..notify import notify
from ..trading import judgment
from ..trading.autotrader import remembered, run_entries, run_exits
from ..events import emit
from ..brain import experience
from ..tenant import EVERYONE, OWNER_ID, acting
from ..trading.broker import Broker, engine_state
from ..trading.risk import pct
from ..trading.valuation import get_portfolio, valuate
from . import lease

log = logging.getLogger("nextrade.engine")


def due(name: str, every: timedelta) -> bool:
    with session_scope() as s:
        j = s.get(ScheduledJob, name)
        return j is None or j.last_run_at is None or utcnow() - j.last_run_at >= every


def done(name: str, status: str = "ok") -> None:
    with session_scope() as s:
        j = s.get(ScheduledJob, name) or ScheduledJob(name=name)
        j.last_run_at, j.last_status = utcnow(), status[:300]
        s.add(j)


def accounts() -> list[int]:
    with session_scope() as s:
        return list(s.scalars(select(Portfolio.id).order_by(Portfolio.id)))


def for_each(uids, fn: Callable[[int], object]) -> tuple[dict[int, object], list[str]]:
    """Même étape pour chaque compte. Un problème sur l'un n'empêche jamais de s'occuper des autres."""
    out, errors = {}, []
    for uid in uids:
        try:
            with acting(uid):
                out[uid] = fn(uid)
        except Exception as e:
            log.exception("Compte %s", uid)
            errors.append(f"{type(e).__name__}: {str(e)[:160]}")
    return out, errors


def run_cycle(trigger: str = "schedule", md: MarketData | None = None, owner: str | None = None, time_budget: float = 200) -> dict:
    """Exécute un cycle pour tous les comptes, si personne d'autre ne le fait déjà."""
    with acting(None):  # aucun compte par défaut : chaque étape personnelle désigne le sien
        return _run_cycle(trigger, md, owner, time_budget)


def _run_cycle(trigger: str, md: MarketData | None, owner: str | None, time_budget: float) -> dict:
    owner = owner or lease.OWNER
    if not lease.acquire(owner):
        return {"status": "busy"}
    md = md or get_market_data()
    now = utcnow()
    interrupted = lease.mark_interrupted()
    with session_scope() as s:
        st = engine_state(s)
        gap = (now - st.last_cycle_at).total_seconds() if st.last_cycle_at else None
        run = EngineRun(runner=owner[:80], trigger=trigger, status="running", gap_seconds=gap)
        s.add(run)
        s.flush()
        rid = run.id
    emit("cycle", "Nouveau passage du moteur", "Positions, puis marchés, puis décisions")
    stats: dict = {}
    if interrupted or (gap and gap > get_settings().engine_stale_seconds):
        _report_gap(gap, interrupted, trigger)
    lease.renew(owner)
    deadline = time.monotonic() + time_budget
    status, error = "ok", ""
    steps: list[tuple[str, Callable]] = [
        ("universe", lambda: _universe(md)), ("positions", lambda: _positions(md)), ("predictions", lambda: _resolve(md)),
        ("scan", lambda: _scan_and_trade(md, owner, deadline)), ("news", lambda: _news(deadline)), ("broker", lambda: _broker(md)), ("lessons", lambda: _lessons(md)), ("snapshot", _snapshot), ("maintenance", _maintenance)]
    for name, fn in steps:
        try:
            stats[name] = fn()
            if errs := stats[name].pop("account_errors", None):
                status = "error"
                error += "".join(f"[{name}] {e}\n" for e in errs)
        except Exception as e:  # une étape en échec ne doit pas empêcher les suivantes, surtout pas les stops
            log.exception("Étape %s", name)
            status = "error"
            error += f"[{name}] {type(e).__name__}: {e}\n{traceback.format_exc(limit=4)}\n"
            stats[name] = {"error": str(e)[:200]}
        if not lease.renew(owner):
            status, error = "interrupted", error + "Bail perdu au profit d'un autre exécutant"
            break
    with session_scope() as s:
        r = s.get(EngineRun, rid)
        r.finished_at, r.status, r.stats, r.error = utcnow(), status, stats, error[:4000]
        if status != "interrupted":
            engine_state(s).last_cycle_at = utcnow()
        if status == "error":
            remember(s, "error", "Erreur pendant un cycle du moteur", error[:1500])
    lease.release(owner)
    n = (stats.get("scan") or {}).get("analysed", 0)
    emit("cycle_end", f"Passage terminé : {n} actif{'s' if n > 1 else ''} analysé{'s' if n > 1 else ''}" if n else "Passage terminé : tous les actifs étaient déjà à jour", f"Prochain dans {get_settings().engine_interval_seconds // 60} minutes environ", analysed=n)
    return {"status": status, "run": rid, "stats": stats}


def _report_gap(gap: float | None, interrupted: int, trigger: str) -> None:
    mins = (gap or 0) / 60
    text = f"Aucun cycle pendant {mins:.0f} minutes." if gap else "Le premier cycle avait été coupé."
    if interrupted:
        text += f" {interrupted} cycle interrompu brutalement."
    text += " Les stops et objectifs sont rejoués sur toute la période manquée."
    with session_scope() as s:
        remember(s, "incident", "Moteur relancé après une interruption", text, data={"gap_seconds": gap, "trigger": trigger})
    if gap and gap > get_settings().engine_stale_seconds:
        notify("engine", "Moteur relancé", text, "/serveur", dedupe_minutes=180)


def _positions(md: MarketData) -> dict:
    """Stops et objectifs de tous les comptes, IA active ou non."""
    with acting(EVERYONE), session_scope() as s:
        uids = sorted(set(s.scalars(select(Position.user_id))))
    res, errors = for_each(uids, lambda uid: Broker(md).refresh_positions())
    mine = res.get(OWNER_ID, {"checked": 0, "closed": [], "errors": []})
    return mine | {"accounts": len(res), "account_errors": errors}


def _news(deadline: float) -> dict:
    """L'IA se renseigne sur ce qu'elle détient et sur ce qu'elle pourrait acheter. Chaque actif est relu au plus une fois par heure."""
    from ..data import news
    if get_settings().environment == "test":
        return {"skipped": "essais"}
    if time.monotonic() > deadline - 30:
        return {"skipped": "plus de temps"}
    with acting(EVERYONE), session_scope() as s:
        held = list(dict.fromkeys(s.scalars(select(Position.symbol))))
        hot = [a.symbol for a in opportunities(s, 12) if a.verdict != "avoid" and a.market != "index"]
    return {"read": news.refresh(list(dict.fromkeys(held + hot)), limit=5)}


def _broker(md: MarketData) -> dict:
    """Reproduit chez le courtier de chaque compte abonné les décisions virtuelles de son IA, s'il en a relié un (argent réel : propriétaire seulement)."""
    from ..courtier.desk import mirror
    with acting(EVERYONE), session_scope() as s:
        uids = sorted(set(s.scalars(select(BrokerAccount.user_id))))
        ok = {u.id for u in s.scalars(select(User).where(User.id.in_(uids))) if active(u)}
    res, errors = for_each([u for u in uids if u in ok], lambda uid: mirror(md))
    return (res.get(OWNER_ID) or {}) | {"accounts": len(res), "account_errors": errors}


def _lessons(md: MarketData) -> dict:
    res, errors = for_each(accounts(), lambda uid: (experience.review_sales(md, uid), experience.second_look(md)))
    return {"reviewed": sum(a for a, _ in res.values()), "second_look": sum(b for _, b in res.values()), "account_errors": errors}


def _universe(md: MarketData) -> dict:
    with session_scope() as s:
        n = s.scalar(select(func.count()).select_from(Asset)) or 0
    out = {}
    if n < 50 or due("seeds", timedelta(days=1)):
        # Ajoute chaque jour les actifs de référence qui manquent encore, par exemple après l'ajout d'une bourse.
        out["seeded"] = seed(md)
        done("seeds", f"{out['seeded']} ajoutés")
    if due("universe", timedelta(hours=1)):
        # Quelques listes par heure : l'univers complet est parcouru en une dizaine d'heures sans brusquer Yahoo.
        r = discover(md, yahoo_steps=4)
        done("universe", f"{r['new']} nouveaux actifs" + (f" ; {len(r['errors'])} erreur(s)" if r["errors"] else ""))
        out |= r
    return out


def _resolve(md: MarketData) -> dict:
    """Compare les prédictions arrivées à échéance au résultat réel."""
    with session_scope() as s:
        pend = [(p.id, p.symbol, p.interval, p.bar_ts, p.horizon, a.provider) for p, a in s.execute(
            select(Prediction, Asset).join(Asset, Asset.symbol == Prediction.symbol).where(Prediction.resolved_at.is_(None), or_(
                *(and_(Prediction.grp == g, Prediction.bar_ts < utcnow() - timedelta(seconds=INTERVAL_SECONDS[i] * (HORIZON[g] + 1))) for g, i in (("crypto", "4h"), ("classic", "1d"))))
            ).order_by(Prediction.bar_ts).limit(400))]
        waiting = s.scalar(select(func.count()).select_from(Prediction).where(Prediction.resolved_at.is_(None))) or 0
    ready = [p for p in pend if utcnow() >= p[3] + timedelta(seconds=INTERVAL_SECONDS[p[2]] * (p[4] + 1))]
    n, by = 0, {}
    for p in ready:
        by.setdefault((p[1], p[2], p[5]), []).append(p)
    for (sym, interval, provider), items in list(by.items())[:15]:
        try:
            df, _ = md.get_candles(sym, interval, provider, 520)
        except DataError:
            continue
        with session_scope() as s:
            for pid, _s, _i, bar, horizon, _p in items:
                i = df.index.searchsorted(pd.Timestamp(bar))
                row = s.get(Prediction, pid)
                if i >= len(df) or df.index[i] != pd.Timestamp(bar):
                    if utcnow() - bar > timedelta(days=60):
                        s.delete(row)  # bougie disparue : résultat invérifiable, donc non compté
                    continue
                if i + horizon >= len(df):
                    continue
                # Même convention que l'entraînement : entrée à l'ouverture suivante, sortie à la clôture de l'horizon.
                ret = float(df["close"].iloc[i + horizon] / df["open"].iloc[i + 1] - 1)
                cost = _round_trip(s, sym)
                row.resolved_at, row.outcome_return, row.outcome_up = utcnow(), ret - cost, ret - cost > 0
                n += 1
                if row.source.startswith("signal:"):
                    _, strat, regime = row.source.split(":")
                    experience.record(s, symbol=sym, market=s.get(Asset, sym).market, strategy=strat, regime=regime, bar_ts=bar, ret=ret - cost, source="signal")
                if row.source == "ensemble" and not row.outcome_up and ret < -0.05:
                    remember(s, "error", f"Avis d'achat démenti : {sym}", f"L'actif a varié de {pct(ret)} dans les {horizon} bougies suivantes.", sym)
    return {"resolved": n, "waiting": waiting - n}


def _round_trip(s, symbol: str) -> float:
    a = s.get(Asset, symbol)
    with acting(OWNER_ID):
        fee = load(s, "fees").get(a.market)
    return 2 * (fee.rate + fee.slippage)


# Fuseau et horaires de chaque bourse, heure locale : les changements d'heure sont ainsi pris en compte.
SESSIONS = [((".PA", ".AS", ".BR", ".LS", ".MC", ".MI", ".DE", ".F", ".SW", ".VI", ".ST", ".CO", ".HE", ".OL", ".IR"), "Europe/Paris", (9, 0), (17, 35)),
            ((".L",), "Europe/London", (8, 0), (16, 35)), ((".T",), "Asia/Tokyo", (9, 0), (15, 30)), ((".HK",), "Asia/Hong_Kong", (9, 30), (16, 10)),
            ((".TW",), "Asia/Taipei", (9, 0), (13, 30)), ((".KS", ".KQ"), "Asia/Seoul", (9, 0), (15, 30)), ((".AX",), "Australia/Sydney", (10, 0), (16, 10)),
            ((".NS", ".BO"), "Asia/Kolkata", (9, 15), (15, 30)), ((".SS", ".SZ"), "Asia/Shanghai", (9, 30), (15, 0)), ((".TO",), "America/Toronto", (9, 30), (16, 5))]
NEW_YORK = ("America/New_York", (9, 30), (16, 5))


def open_now(symbol: str, market: str, now: datetime) -> bool:
    """Bourse ouverte, d'après l'heure locale de la place (jours fériés ignorés : ils coûtent seulement quelques analyses inutiles)."""
    from zoneinfo import ZoneInfo
    if market == "crypto":
        return True
    if market in ("forex", "commodity", "index") or symbol.endswith(("=X", "=F")) or symbol.startswith("^"):
        return now.weekday() < 5  # quasiment 24 heures sur 24 en semaine
    tz, start, end = next(((z, a, b) for suf, z, a, b in SESSIONS if symbol.endswith(suf)), NEW_YORK)
    t = now.astimezone(ZoneInfo(tz))
    return t.weekday() < 5 and start <= (t.hour, t.minute) <= end


def _pick(budget: int) -> list[Asset]:
    """Positions d'abord, puis favoris, puis les actifs analysés il y a le plus longtemps.
    Une crypto est revue toutes les 12 minutes ; une action toutes les 25 minutes quand sa bourse est ouverte, et rarement quand elle est fermée.

    Le tri et les limites sont faits par la base : l'offre gratuite de Supabase plafonne aussi le volume de données lu.
    """
    now = utcnow()
    last = Asset.last_analyzed_at
    with acting(EVERYONE), session_scope() as s:
        held, fav = list(s.scalars(select(Position.symbol))), list(s.scalars(select(Favorite.symbol)))
        out = list(s.scalars(select(Asset).where(Asset.symbol.in_(held), or_(last.is_(None), last < now - timedelta(minutes=14)))))
        # Quota par fournisseur : Binance, rapide, n'est pas ralenti par Yahoo, et inversement. Yahoo est ménagé : environ 500 demandes par heure.
        for provider, quota, wait in (("binance", budget, timedelta(minutes=12)), ("yahoo", min(18, budget // 2), timedelta(minutes=25))):
            q = select(Asset).where(Asset.active, Asset.failures < 6, Asset.provider == provider, Asset.symbol.not_in(held), or_(last.is_(None), last < now - wait))
            q = q.order_by(Asset.symbol.in_(fav).desc(), last.asc().nulls_first(), Asset.turnover_eur.desc().nulls_last()).limit(quota * 6)
            rows = [a for a in s.scalars(q) if a.last_analyzed_at is None or now - a.last_analyzed_at >= (wait if open_now(a.symbol, a.market, now) else timedelta(hours=8)) * (1 + a.failures)]
            out += rows[:quota]
    crypto = [a for a in out if a.provider != "yahoo"]
    yahoo = [a for a in out if a.provider == "yahoo"]
    room = max(budget - len(yahoo), budget // 2)
    return crypto[:room] + yahoo


def _scan_and_trade(md: MarketData, owner: str, deadline: float) -> dict:
    with session_scope() as s:
        ctx: dict[str, Context] = {g: load_context(s, g) for g in ("crypto", "classic")}
    uids = accounts()
    with acting(EVERYONE), session_scope() as s:
        watched: dict[int, set[str]] = {u: set() for u in uids}
        for m in (Favorite, Position):
            for u, sym in s.execute(select(m.user_id, m.symbol)):
                watched.setdefault(u, set()).add(sym)
    picks = _pick(get_settings().scan_budget)
    results: list[Result] = []
    names: dict[str, str] = {}
    fails, tried, skipped, new = [], 0, 0, 0
    for i, a in enumerate(picks):
        if time.monotonic() > deadline:
            break
        if not md.available(a.provider) and not any(md.available(x) for x in md.fallback.get(a.provider, [])):
            skipped += 1
            continue
        if i % 5 == 4:
            lease.renew(owner)
        tried += 1
        ok, fatal = False, False
        try:
            r = asset_result(md, a, ctx[group_of(a.market)])
            ok = True
        except NotFound as e:
            fatal = True
            fails.append(f"{a.symbol} : {e}")
        except DataError as e:
            # Historique court ou bourse fermée longtemps : propre à l'actif, pas au fournisseur.
            fatal = "insuffisant" in str(e) or "trop ancienne" in str(e) or "figés" in str(e)
            fails.append(f"{a.symbol} : {e}")
        with session_scope() as s:
            row = s.get(Asset, a.symbol)
            row.last_analyzed_at = utcnow()
            row.failures = 0 if ok else row.failures + (1 if fatal else 0)
            if ok:
                names[a.symbol] = a.name
                first = store(s, r)
                new += first
                results.append(r)
        if ok:
            emit("analysis", a.name, r.components[0]["detail"], a.symbol, score=r.score, verdict=r.verdict, regime=r.regime, market=a.market, price=r.price, new=first)
        if ok and first:
            _alerts(r, a, watched)
    if any(r.market != "crypto" for r in results):
        # Yahoo a répondu pour d'autres actifs : ceux-ci sont donc bien inconnus, et non victimes d'une panne.
        unknown = [f.split(" : ")[0] for f in fails if UNCLEAR in f]
        with session_scope() as s:
            for a in s.scalars(select(Asset).where(Asset.symbol.in_(unknown))):
                a.failures += 1
    provider_fails = [f for f in fails if not any(k in f for k in ("insuffisant", "trop ancienne", "figés", "Aucune donnée", "Paire"))]
    _data_guard(tried, len(provider_fails), skipped, len(picks))

    broker = Broker(md)
    with session_scope() as s:
        # Sans abonnement actif, l'IA cesse d'acheter et de vendre pour ce compte.
        trading = [uid for uid, u in s.execute(select(Portfolio.id, User).outerjoin(User, User.id == Portfolio.id).where(Portfolio.ai_enabled).order_by(Portfolio.id)).all() if u is None or active(u)]
    signals = results + remembered({r.symbol for r in results}) if trading else []
    res, errors = for_each(trading, lambda uid: (run_exits(broker, results) + judgment.manage(broker), run_entries(broker, signals)))
    if trading and utcnow().hour >= 21 and due("journal", timedelta(hours=20)):
        for_each(trading, lambda uid: judgment.journal())
        done("journal")
    sold, bought = res.get(OWNER_ID, ([], []))
    return {"analysed": len(results), "new": new, "tried": tried, "skipped": skipped, "failures": fails[:12], "bought": bought, "sold": sold, "accounts": len(trading),
            "account_errors": errors}


def _alerts(r: Result, a: Asset, watched: dict[int, set[str]]) -> None:
    for uid, symbols in watched.items():
        with acting(uid):
            _alert(r, a, symbols)


def _alert(r: Result, a: Asset, watched: set[str]) -> None:
    if r.verdict == "buy":
        notify("opportunity", f"Opportunité : {a.name}", f"Score {r.score:.0f}/100 · {r.components[0]['detail']}", f"/actif/{a.symbol}", dedupe_minutes=720)
    if a.symbol in watched and (r.indicators.get("vol_rank") or 0) > 0.95:
        notify("volatility", f"Forte volatilité : {a.name}", "Plus élevée que 95 % des 250 dernières bougies", f"/actif/{a.symbol}", dedupe_minutes=1440)


def _data_guard(tried: int, failed: int, skipped: int, total: int) -> None:
    """Suspend les nouveaux achats lorsque les fournisseurs répondent mal ; reprend seul quand ils se rétablissent."""
    bad = total >= 4 and (failed + skipped) / total > 0.5
    reason = f"{failed + skipped} actifs sur {total} sans données fiables au dernier cycle" if bad else ""
    with session_scope() as s:
        st = engine_state(s)
        if total < 4:
            return
        was = st.data_suspended
        st.data_suspended, st.data_reason = bad, reason
        if bad and not was:
            remember(s, "incident", "Nouveaux achats suspendus : données insuffisantes", reason)
        if was and not bad:
            remember(s, "incident", "Données rétablies, achats de nouveau autorisés")
    if bad and not was:
        notify("connection", "Problème de données", reason + ". Les nouveaux achats sont suspendus.", "/serveur", dedupe_minutes=180)
    elif was and not bad:
        notify("connection", "Données rétablies", "Les achats sont de nouveau autorisés.", "/serveur", dedupe_minutes=180)


def _snapshot() -> dict:
    res, errors = for_each(accounts(), lambda uid: _snapshot_one())
    return {"equity": res.get(OWNER_ID), "accounts": len(res), "account_errors": errors}


def _snapshot_one() -> float:
    today = utcnow().date().isoformat()
    tripped = ""
    with session_scope() as s:
        pf, limits = get_portfolio(s), load(s, "risk")
        v = valuate(s)
        if pf.day != today:
            pf.day, pf.day_start_equity = today, v.equity
        pf.peak_equity = max(pf.peak_equity, v.equity)
        v = valuate(s)
        if not pf.halted and v.drawdown <= -limits.max_drawdown:
            tripped = f"Perte de {pct(-v.drawdown)} depuis le plus haut (limite {pct(limits.max_drawdown)})"
            pf.halted, pf.halt_reason, pf.halted_at = True, tripped, utcnow()
            remember(s, "incident", "Coupe-circuit déclenché", tripped + ". Aucun nouvel achat avant réarmement manuel.")
        last = s.scalar(select(EquitySnapshot).order_by(EquitySnapshot.id.desc()).limit(1))
        if last is None or utcnow() - last.at >= timedelta(minutes=14) or abs(last.equity - v.equity) > 0.002 * v.equity:
            s.add(EquitySnapshot(equity=v.equity, cash=v.cash, exposure=v.exposure, drawdown=v.drawdown))
    if tripped:
        notify("risk", "Coupe-circuit déclenché", tripped + ". Aucun nouvel achat avant votre accord.", "/risques")
    return round(v.equity, 2)


def _maintenance() -> dict:
    if not due("maintenance", timedelta(hours=24)):
        return {}
    now = utcnow()
    with acting(EVERYONE), session_scope() as s:
        # Écarts sans ordre et signaux déjà versés à l'expérience : très nombreux, inutiles après quelques jours.
        s.execute(delete(Decision).where(Decision.outcome == "skipped", Decision.at < now - timedelta(days=14)))
        s.execute(delete(Prediction).where(Prediction.source.startswith("signal:"), Prediction.resolved_at < now - timedelta(days=7)))
        experience.clean(s)
        from ..data import news
        news.clean(s)
        s.execute(delete(ChatMessage).where(ChatMessage.at < now - timedelta(days=120)))
        # Base gratuite limitée à 500 Mo : les transactions et les versions sont conservées, le reste est borné.
        for model, col, days in ((Analysis, Analysis.created_at, 30), (Decision, Decision.at, 365), (Notification, Notification.at, 60), (EngineRun, EngineRun.started_at, 21),
                                 (AuditLog, AuditLog.at, 180), (MemoryEvent, MemoryEvent.at, 730), (CandleCache, CandleCache.fetched_at, 30), (Backtest, Backtest.created_at, 120)):
            s.execute(delete(model).where(col < now - timedelta(days=days)))
        # Courbe du capital : un point par jour au-delà de 30 jours.
        day = func.date(EquitySnapshot.at)
        keep = select(func.max(EquitySnapshot.id)).group_by(EquitySnapshot.user_id, day)
        s.execute(delete(EquitySnapshot).where(EquitySnapshot.at < now - timedelta(days=30), EquitySnapshot.id.not_in(keep)))
        # Actifs disparus des classements : ils ne sont plus analysés, sauf s'ils sont suivis.
        used = or_(Asset.symbol.in_(select(Position.symbol)), Asset.symbol.in_(select(Favorite.symbol)))
        for a in s.scalars(select(Asset).where(Asset.last_seen_at < now - timedelta(days=21), Asset.market.in_(("crypto", "stock", "etf")), ~Asset.source.startswith("Liste"), ~used)):
            a.active = False
        for a in s.scalars(select(Asset).where(Asset.failures >= 6)):
            if a.last_analyzed_at and now - a.last_analyzed_at > timedelta(days=7):
                a.failures = 3  # nouvelle chance hebdomadaire
    from ..brain.learning import review_models
    alerts: list[tuple] = []
    with session_scope() as s:
        review_models(s, lambda *a: alerts.append(a))
    for a in alerts:
        notify(*a)
    done("maintenance")
    return {"done": True}


def opportunities(s, limit: int = 50) -> list[Analysis]:
    rows = latest_analyses(s, light=True)
    active = set(s.scalars(select(Asset.symbol).where(Asset.active, Asset.tradable)))
    return sorted((a for a in rows.values() if a.symbol in active), key=lambda a: (a.verdict != "buy", a.verdict == "avoid", -a.score))[:limit]
