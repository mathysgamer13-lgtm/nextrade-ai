"""Pont entre l'IA virtuelle et un vrai courtier.

L'IA continue d'apprendre et de décider sur l'argent virtuel. Ce module ne fait que reproduire ses décisions sur actions et ETF, à l'échelle
d'un plafond choisi. Compte démo : envoi direct possible. Argent réel : chaque achat est une proposition que l'utilisateur confirme, tant que
l'IA n'a pas fait ses preuves ; les verrous sont vérifiés ici, côté serveur, à chaque fois.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import math
import time
from datetime import timedelta

from cryptography.fernet import Fernet
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from ..brain.memory import remember
from ..config import get_settings
from ..data.base import DataError
from ..data.service import MarketData
from ..db import session_scope, utcnow
from ..events import emit
from ..models import Asset, BrokerAccount, BrokerOrder, Portfolio, Trade, User
from ..notify import notify
from ..tenant import current_uid
from ..trading.risk import eur
from ..trading.valuation import get_portfolio, valuate
from .t212 import T212, CourtierError, Incertain

log = logging.getLogger("nextrade.courtier")
MODES = {"demo": "Démo", "live": "Argent réel"}
OPEN = ("sending", "sent", "unknown")
# Verrous avant l'argent réel, puis avant que l'IA puisse envoyer sans demander.
DEMO_ORDERS, DEMO_DAYS = 10, 7
PROOF_SELLS, PROOF_DAYS = 100, 90
BENCHMARK = ("IWDA.AS", "etf MSCI World")
PER_ORDER, DAY_LOSS = 0.25, 0.05
# Place de cotation : suffixe Yahoo → fin du code Trading 212 et devises possibles.
PLACES = {"": ("_US_EQ", {"USD"}), "PA": ("p_EQ", {"EUR"}), "DE": ("d_EQ", {"EUR"}), "AS": ("a_EQ", {"EUR"}), "MI": ("m_EQ", {"EUR"}), "MC": ("e_EQ", {"EUR"}),
          "L": ("l_EQ", {"GBX", "GBP", "USD", "EUR"}), "SW": ("s_EQ", {"CHF"})}


def _fernet() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"courtier:" + get_settings().secret_key.encode()).digest()))


factory = T212  # remplacé dans les tests


def client(a: BrokerAccount) -> T212:
    key, _, secret = _fernet().decrypt(a.secret).decode().partition("\n")
    return factory(a.mode, key, secret)


def account(s: Session, mode: str) -> BrokerAccount | None:
    return s.scalar(select(BrokerAccount).where(BrokerAccount.mode == mode))


# --- Correspondance des actifs -------------------------------------------------------
_book: tuple[float, dict] = (0.0, {})


def book(c: T212) -> dict[tuple[str, str], dict]:
    """Instruments du courtier, gardés une journée en mémoire (une seule demande autorisée par minute)."""
    global _book
    if time.time() - _book[0] > 86400 or not _book[1]:
        out = {}
        for i in c.instruments():
            if i.get("type") in ("STOCK", "ETF"):
                for end, _ in PLACES.values():
                    if i["ticker"].endswith(end) and (end == "_US_EQ" or not i["ticker"].endswith("_US_EQ")):
                        out[(str(i.get("shortName", "")).upper(), end)] = {"ticker": i["ticker"], "name": i.get("name", ""), "currency": i.get("currencyCode", ""), "max": i.get("maxOpenQuantity")}
        _book = (time.time(), out)
    return _book[1]


def lookup(c: T212, symbol: str) -> dict | None:
    base, _, place = symbol.partition(".")
    if place not in PLACES:
        return None
    end, currencies = PLACES[place]
    i = book(c).get((base.replace("-", ".").upper(), end))
    return i if i and i["currency"].upper() in currencies else None


# --- Verrous -----------------------------------------------------------------------------
def gates(s: Session) -> dict:
    """Ce qu'il reste à prouver : techniquement avant l'argent réel, puis par les résultats avant le pilotage automatique."""
    first = s.scalar(select(func.min(BrokerOrder.sent_at)).where(BrokerOrder.mode == "demo", BrokerOrder.status == "filled"))
    n = s.scalar(select(func.count()).select_from(BrokerOrder).where(BrokerOrder.mode == "demo", BrokerOrder.status == "filled")) or 0
    lost = s.scalar(select(func.count()).select_from(BrokerOrder).where(BrokerOrder.mode == "demo", BrokerOrder.status.in_(("unknown", "sending")))) or 0
    days = (utcnow() - first).days if first else 0
    live = [{"label": f"{DEMO_ORDERS} ordres réussis en démo", "value": min(n, DEMO_ORDERS), "goal": DEMO_ORDERS, "ok": n >= DEMO_ORDERS},
            {"label": f"{DEMO_DAYS} jours d'essai en démo", "value": min(days, DEMO_DAYS), "goal": DEMO_DAYS, "ok": days >= DEMO_DAYS},
            {"label": "Aucun ordre au sort inconnu", "value": 0 if lost else 1, "goal": 1, "ok": not lost}]
    pf = get_portfolio(s)
    sells = s.scalar(select(func.count()).select_from(Trade).where(Trade.side == "sell", Trade.managed_by == "auto")) or 0
    age = (utcnow() - pf.created_at).days
    ret = valuate(s).equity / pf.initial_cash - 1
    ref = _benchmark(pf)
    auto = [{"label": f"{PROOF_SELLS} ventes virtuelles de l'IA", "value": min(sells, PROOF_SELLS), "goal": PROOF_SELLS, "ok": sells >= PROOF_SELLS},
            {"label": f"{PROOF_DAYS} jours de recul", "value": min(age, PROOF_DAYS), "goal": PROOF_DAYS, "ok": age >= PROOF_DAYS},
            {"label": "Mieux qu'un simple ETF mondial", "value": 1 if ref is not None and ret > max(0, ref) else 0, "goal": 1, "ok": ref is not None and ret > max(0, ref)}]
    return {"live": live, "live_ok": all(x["ok"] for x in live), "auto": auto, "auto_ok": all(x["ok"] for x in auto), "virtual_return": ret, "benchmark_return": ref}


def _benchmark(pf: Portfolio) -> float | None:
    from ..data.service import get_market_data
    try:
        df, _ = get_market_data().get_candles(BENCHMARK[0], "1d", "yahoo", 400)
        past = df[df.index <= pf.created_at]
        return float(df["close"].iloc[-1] / past["close"].iloc[-1] - 1) if len(past) else None
    except (DataError, IndexError):
        return None


# --- Compte --------------------------------------------------------------------------------
def link(mode: str, key: str, secret: str, consent: bool = False, cap: float = 100.0) -> None:
    with session_scope() as s:
        u = s.get(User, current_uid())
        if u is None or (mode == "live" and u.role != "owner"):
            raise CourtierError("L'argent réel est réservé au propriétaire du site : faire investir l'argent d'autres personnes demande un agrément")
        if mode == "live":
            if not gates(s)["live_ok"]:
                raise CourtierError("Les essais en démo ne sont pas terminés")
            if not consent:
                raise CourtierError("Confirmez votre majorité et les risques")
        last = s.scalar(select(func.max(Trade.id))) or 0
    c = factory(mode, key, secret)
    d = c.summary()
    if d.get("currency") != "EUR":
        raise CourtierError(f"Ce compte est en {d.get('currency')} : seul un compte en euros est accepté")
    now = utcnow()
    with session_scope() as s:
        a = account(s, mode) or BrokerAccount(mode=mode)
        a.secret = _fernet().encrypt(f"{key}\n{secret}".encode())
        a.currency, a.error, a.paused, a.pause_reason, a.autopilot = "EUR", "", False, "", mode == "demo"
        a.cap_eur, a.consent_at = cap, now if mode == "live" else None
        a.last_trade_id = last  # seules les décisions à venir sont reproduites
        a.created_at = now
        s.add(a)
        remember(s, "params", f"Courtier relié : {MODES[mode]}", f"Plafond {eur(cap)}.")
    sync(mode)


def sync(mode: str) -> None:
    """Met à jour le solde, les positions et le sort des ordres envoyés."""
    with session_scope() as s:
        a = account(s, mode)
        if a is None:
            raise CourtierError("Aucun compte relié")
        c = client(a)
        todo = [(o.id, o.broker_id, o.ticker, o.quantity if o.side == "buy" else -o.quantity, o.sent_at) for o in s.scalars(select(BrokerOrder).where(
            BrokerOrder.mode == mode, BrokerOrder.status.in_(OPEN)))]
    try:
        d, pos = c.summary(), c.positions()
        past = {str(h["order"]["id"]): h for h in c.history()} if todo else {}
    except CourtierError as e:
        with session_scope() as s:
            account(s, mode).error = str(e)[:300]
        raise
    for oid, bid, ticker, qty, sent in todo:
        h = past.get(bid) if bid else _find(past, ticker, qty, sent)
        o = h["order"] if h else None
        if o is None and bid:
            try:
                o = c.order(bid)
            except CourtierError:
                continue
        with session_scope() as s:
            row = s.get(BrokerOrder, oid)
            if o is not None:
                _settle(row, o, (h or {}).get("fill"))
            elif row.status in ("unknown", "sending") and sent and utcnow() - sent > timedelta(hours=1):
                # Introuvable une heure plus tard dans l'historique du courtier : il n'est jamais arrivé.
                row.status, row.error, row.closed_at = "rejected", "Introuvable chez le courtier : jamais reçu", utcnow()
    today = utcnow().date().isoformat()
    with session_scope() as s:
        a = account(s, mode)
        total = float(d["totalValue"])
        a.snapshot = {"total": total, "cash": float(d["cash"]["availableToTrade"]), "invested": float(d["investments"]["currentValue"]), "unrealized": float(d["investments"]["unrealizedProfitLoss"]),
                      "realized": float(d["investments"]["realizedProfitLoss"]),
                      "positions": [{"ticker": p["instrument"]["ticker"], "name": p["instrument"]["name"], "currency": p["instrument"]["currency"], "quantity": p["quantity"],
                                     "available": p["quantityAvailableForTrading"], "price": p["currentPrice"], "average": p["averagePricePaid"], "value": p["walletImpact"]["currentValue"],
                                     "pnl": p["walletImpact"]["unrealizedProfitLoss"], "cost": p["walletImpact"]["totalCost"]} for p in pos]}
        a.synced_at, a.error = utcnow(), ""
        if a.day != today:
            a.day, a.day_start = today, total
        # Perte du jour rapportée au plafond confié, et non à tout le compte : l'utilisateur peut y avoir d'autres placements.
        if not a.paused and a.day_start - total > max(DAY_LOSS * a.cap_eur, 1) and (a.snapshot["invested"] > 0):
            a.paused, a.pause_reason = True, f"Perte de {eur(a.day_start - total)} aujourd'hui"
            remember(s, "incident", f"Courtier arrêté ({MODES[mode]})", a.pause_reason)
            notify("risk", f"Courtier arrêté : {MODES[mode]}", a.pause_reason + ". Plus aucun achat sans votre accord.", "/courtier")


def _find(past: dict, ticker: str, qty: float, sent) -> dict | None:
    """Retrouve un ordre dont la réponse s'est perdue : même valeur, même quantité, même moment."""
    from datetime import datetime
    for h in past.values():
        o = h["order"]
        if o.get("ticker") == ticker and abs(float(o.get("quantity") or 0) - qty) < 1e-6 and o.get("initiatedFrom") == "API" and sent:
            at = datetime.fromisoformat(o["createdAt"].replace("Z", "+00:00"))
            if abs((at - sent).total_seconds()) < 180:
                return h
    return None


def _settle(row: BrokerOrder, o: dict, fill: dict | None = None) -> None:
    st = o.get("status")
    row.broker_id = str(o.get("id") or row.broker_id)
    if st == "FILLED":
        impact = (fill or {}).get("walletImpact") or {}
        row.status, row.closed_at = "filled", utcnow()
        row.fill_qty = abs(float(o.get("filledQuantity") or (fill or {}).get("quantity") or row.quantity))
        row.fill_value = abs(float(impact["netValue"])) if impact.get("netValue") is not None else row.fill_value
    elif st in ("REJECTED", "CANCELLED"):
        row.status, row.closed_at, row.error = "rejected", utcnow(), "Refusé par le courtier" if st == "REJECTED" else "Annulé chez le courtier"
    else:
        row.status = "sent"


# --- Ordres --------------------------------------------------------------------------------------
def held_by_ia(s: Session, mode: str, symbol: str) -> float:
    q = select(BrokerOrder.side, func.sum(BrokerOrder.fill_qty)).where(BrokerOrder.mode == mode, BrokerOrder.symbol == symbol, BrokerOrder.origin == "ia",
                                                                       BrokerOrder.status == "filled").group_by(BrokerOrder.side)
    d = dict(s.execute(q).all())
    return max(0.0, (d.get("buy") or 0) - (d.get("sell") or 0))


def checks(a: BrokerAccount, side: str, amount: float, engaged: float, quote_ok: str) -> list[dict]:
    snap = a.snapshot or {}
    out = [("Compte à jour", bool(a.synced_at and utcnow() - a.synced_at < timedelta(minutes=10)), "Solde relu chez le courtier il y a moins de 10 minutes"), ("Marché ouvert et prix récent", not quote_ok, quote_ok or "Oui")]
    if side == "buy":
        out += [("Pas d'arrêt en cours", not a.paused, a.pause_reason or ("Arrêt d'urgence actif" if a.paused else "Aucun")),
                ("Plafond total", engaged + amount <= a.cap_eur + 0.01, f"{eur(engaged)} engagés, {eur(amount)} demandés, {eur(a.cap_eur)} au maximum"),
                ("Taille de l'ordre", amount <= a.cap_eur * PER_ORDER + 0.01, f"{eur(a.cap_eur * PER_ORDER)} au maximum par ordre"),
                ("Argent disponible", amount * 1.01 <= float(snap.get("cash", 0)), f"{eur(float(snap.get('cash', 0)))} disponibles chez le courtier")]
    out.append(("Montant minimal", amount >= 1, "1 € au moins"))
    return [{"name": n, "ok": ok, "detail": d} for n, ok, d in out]


def engaged(s: Session, mode: str, snap: dict) -> float:
    """Argent déjà engagé par ce site : achats aboutis moins ventes, plus les achats dont le sort n'est pas encore connu."""
    total = 0.0
    for o in s.scalars(select(BrokerOrder).where(BrokerOrder.mode == mode, BrokerOrder.status.in_(("filled", *OPEN)))):
        v = o.fill_value or o.amount_eur
        total += v if o.side == "buy" else -v if o.status == "filled" else 0
    return max(0.0, total)


def propose(md: MarketData, mode: str, symbol: str, side: str, client_id: str, *, amount: float | None = None, fraction: float = 1.0, origin: str = "manual", reason: str = "",
            minutes: int = 10) -> dict:
    """Prépare un ordre et le contrôle, sans rien envoyer."""
    with session_scope() as s:
        a, asset = account(s, mode), s.get(Asset, symbol)
        if a is None:
            raise CourtierError("Aucun compte relié")
        if asset is None or asset.market not in ("stock", "etf"):
            raise CourtierError("Le courtier relié ne permet ici que les actions et les ETF")
        old = s.scalar(select(BrokerOrder).where(BrokerOrder.mode == mode, BrokerOrder.client_id == client_id))
        if old:
            return {"id": old.id, "checks": [], "ok": old.status == "proposed"}
        stale = a.synced_at is None or utcnow() - a.synced_at > timedelta(minutes=3)
        c = client(a)
    i = lookup(c, symbol)
    if i is None:
        raise CourtierError(f"{asset.name} n'est pas proposé par ce courtier")
    if stale:
        sync(mode)
    bad = ""
    try:
        q = md.get_quote(symbol, asset.provider, 60)
        fx = md.fx_to_eur(q.currency)
        if q.market_open is False:
            bad = "Marché fermé"
        elif (utcnow() - q.as_of).total_seconds() > 2700:
            bad = "Dernier prix trop ancien"
    except DataError as e:
        raise CourtierError(f"Prix indisponible : {e}") from e
    unit = q.price * fx
    with session_scope() as s:
        a = account(s, mode)
        if side == "buy":
            qty = math.floor((amount or 0) / unit * 100) / 100
        else:
            own = next((p for p in (a.snapshot or {}).get("positions", []) if p["ticker"] == i["ticker"]), None)
            free = float(own["available"]) if own else 0.0
            if origin == "ia":  # l'IA ne vend que ce qu'elle a acheté, jamais vos autres actions
                free = min(free, held_by_ia(s, mode, symbol))
            qty = math.floor(free * min(1.0, max(0.0, fraction)) * 1e4) / 1e4 if fraction < 1 else free
            if qty <= 0:
                raise CourtierError("Rien à vendre sur cet actif")
        ch = checks(a, side, qty * unit, engaged(s, mode, a.snapshot), bad)
        o = BrokerOrder(mode=mode, client_id=client_id[:80], symbol=symbol, ticker=i["ticker"], name=asset.name, side=side, quantity=qty, amount_eur=round(qty * unit, 2), origin=origin,
                        status="proposed" if all(x["ok"] for x in ch) else "rejected", reason=reason, error="" if all(x["ok"] for x in ch) else next(x["name"] + " : " + x["detail"] for x in ch if not x["ok"])[:300],
                        expires_at=utcnow() + timedelta(minutes=minutes))
        s.add(o)
        s.flush()
        return {"id": o.id, "checks": ch, "ok": o.status == "proposed"}


def send(oid: int) -> BrokerOrder:
    """Envoie un ordre proposé, une seule fois quoi qu'il arrive : le passage à « sending » est enregistré avant l'appel."""
    with session_scope() as s:
        o = s.get(BrokerOrder, oid)
        if o is None:
            raise CourtierError("Ordre introuvable")
        a = account(s, o.mode)
        if a is None:
            raise CourtierError("Aucun compte relié")
        if o.mode == "live" and (u := s.get(User, current_uid())) is not None and u.role != "owner":
            raise CourtierError("L'argent réel est réservé au propriétaire du site")
        if a.paused and o.side == "buy":
            raise CourtierError("Arrêt d'urgence actif : aucun achat")
        if o.expires_at and o.expires_at < utcnow():
            s.execute(update(BrokerOrder).where(BrokerOrder.id == oid, BrokerOrder.status == "proposed").values(status="expired", closed_at=utcnow()))
            s.commit()
            raise CourtierError("Proposition expirée : le prix a pu changer")
        if o.side == "buy" and engaged(s, o.mode, a.snapshot) + o.amount_eur > a.cap_eur + 0.01:
            raise CourtierError("Plafond total dépassé")
        won = s.execute(update(BrokerOrder).where(BrokerOrder.id == oid, BrokerOrder.status == "proposed").values(status="sending", sent_at=utcnow())).rowcount
        c, mode = client(a), o.mode
        ticker, qty = o.ticker, o.quantity if o.side == "buy" else -o.quantity
    if won != 1:
        raise CourtierError("Cet ordre a déjà été traité")
    res, err, status = None, "", "sent"
    try:
        res = c.market(ticker, qty)
    except Incertain as e:
        status, err = "unknown", f"{e}. Sort inconnu : il sera vérifié dans l'historique du courtier et ne sera pas renvoyé"
    except CourtierError as e:
        status, err = "rejected", str(e)
    except Exception as e:  # tout imprévu après l'envoi est traité comme un envoi possible
        log.exception("Envoi au courtier")
        status, err = "unknown", f"Erreur inattendue ({type(e).__name__})"
    with session_scope() as s:
        o = s.get(BrokerOrder, oid)
        o.status, o.error = status, err[:300]
        if res:
            _settle(o, res)
        if o.status == "rejected":
            o.closed_at = utcnow()
        s.flush()
        s.expunge(o)
    verb = "Achat" if o.side == "buy" else "Vente"
    label = {"filled": "exécuté", "sent": "envoyé", "unknown": "au sort inconnu", "rejected": "refusé"}[o.status]
    emit(o.side if o.status in ("filled", "sent") else "rejected", f"{MODES[mode]} : {verb.lower()} {label}, {o.name}", o.error or o.reason, o.symbol, amount=o.amount_eur, origin="auto" if o.origin == "ia" else "manual")
    notify("buy" if o.side == "buy" else "sell", f"{MODES[mode]} : {verb.lower()} {label}", f"{o.name}, {eur(o.amount_eur)}" + (f". {o.error}" if o.error else ""), "/courtier")
    return o


# --- Miroir de l'IA virtuelle ---------------------------------------------------------------------------
def mirror(md: MarketData) -> dict:
    """Reproduit les décisions virtuelles de l'IA prises depuis le dernier passage. Appelé à chaque cycle, pour le propriétaire."""
    out: dict = {}
    with session_scope() as s:
        modes = list(s.scalars(select(BrokerAccount.mode)))
        s.execute(update(BrokerOrder).where(BrokerOrder.status == "proposed", BrokerOrder.expires_at < utcnow()).values(status="expired", closed_at=utcnow()))
    for mode in modes:
        try:
            sync(mode)
        except CourtierError as e:
            out[mode] = {"error": str(e)[:200]}
            continue
        with session_scope() as s:
            a = account(s, mode)
            todo = list(s.scalars(select(Trade).where(Trade.id > a.last_trade_id, Trade.managed_by == "auto", or_(Trade.origin != "manual", Trade.side == "sell")).order_by(Trade.id)))
            equity = valuate(s).equity
            base = min(a.cap_eur, float(a.snapshot.get("total", 0)))
            free_hand = a.autopilot and (mode == "demo" or gates(s)["auto_ok"])
            if todo:
                a.last_trade_id = todo[-1].id  # avancé avant l'envoi : une coupure fait perdre une copie, jamais doubler un ordre
        n = 0
        for t in todo:
            if t.market not in ("stock", "etf") or utcnow() - t.executed_at > timedelta(minutes=45) and t.side == "buy":
                continue
            protective = t.side == "sell"
            try:
                p = propose(md, mode, t.symbol, t.side, f"ia:{t.id}", amount=min(t.notional_eur / max(equity, 1) * base, a.cap_eur * PER_ORDER), origin="ia", reason=t.reason,
                            minutes=1440 if protective else 45)
                if not p["ok"]:
                    continue
                n += 1
                if free_hand:
                    send(p["id"])
                else:
                    name = s_name(t.symbol)
                    notify("opportunity", f"{MODES[mode]} : l'IA propose {'de vendre' if protective else 'd’acheter'}", f"{name}. Rien n'est envoyé sans votre accord.", "/courtier")
            except CourtierError as e:
                log.info("Miroir %s %s : %s", mode, t.symbol, e)
        out[mode] = {"copied": n}
    return out


def s_name(symbol: str) -> str:
    with session_scope() as s:
        a = s.get(Asset, symbol)
        return a.name if a else symbol


def stop_all() -> int:
    """Arrêt d'urgence : plus aucun achat, propositions annulées. Les ventes restent possibles."""
    with session_scope() as s:
        n = 0
        for a in s.scalars(select(BrokerAccount)):
            a.paused, a.pause_reason = True, "Arrêt d'urgence demandé"
            n += 1
        s.execute(update(BrokerOrder).where(BrokerOrder.status == "proposed").values(status="cancelled", closed_at=utcnow()))
        remember(s, "params", "Arrêt d'urgence du courtier", "Aucun achat ne peut plus partir.")
        return n



