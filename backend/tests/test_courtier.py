"""Pont vers un vrai courtier, essayé contre un faux Trading 212."""
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app.courtier import desk
from app.courtier.t212 import T212, CourtierError, Incertain
from app.db import session_scope, utcnow
from app.models import BrokerAccount, BrokerOrder, Portfolio, Trade, User
from app.tenant import acting
from app.trading.broker import Broker, Order
from app.trading.valuation import get_portfolio

from .fake_t212 import Fake


@pytest.fixture
def t212(monkeypatch):
    f = Fake()
    made = []

    def build(mode, key, secret):
        made.append((mode, key, secret))
        return T212(mode, key, secret, httpx.Client(base_url="https://faux/api/v0", transport=httpx.MockTransport(f)))
    monkeypatch.setattr(desk, "factory", build)
    monkeypatch.setattr(desk, "_book", (0.0, {}))
    f.made = made
    with session_scope() as s:
        s.add(User(id=1, email="a@b.fr", role="owner"))
    return f


def linked(cap=1000.0):
    desk.link("demo", "cle-publique", "secret-tres-long", cap=cap)


def orders(**k):
    with session_scope() as s:
        return list(s.scalars(select(BrokerOrder).filter_by(**k).order_by(BrokerOrder.id)))


def test_cles_chiffrees_et_jamais_rendues(auth, t212):
    linked()
    with session_scope() as s:
        a = desk.account(s, "demo")
        assert b"secret-tres-long" not in a.secret and b"cle-publique" not in a.secret
    r = auth.get("/api/broker")
    assert r.status_code == 200 and "secret-tres-long" not in r.text and "cle-publique" not in r.text


@pytest.fixture
def auth(client, t212):
    """Le propriétaire existe déjà (créé par t212) : on lui ouvre une session."""
    from app.security import COOKIE, create_session
    with session_scope() as s:
        client.cookies.set(COOKIE, create_session(s, s.get(User, 1), "test"))
    return client


def test_correspondance_des_actifs(seeded, t212):
    c = desk.factory("demo", "a", "b")
    assert desk.lookup(c, "AAPL")["ticker"] == "AAPL_US_EQ"
    assert desk.lookup(c, "MC.PA")["ticker"] == "MCp_EQ"  # LVMH à Paris, pas Moelis (MC) à New York
    assert desk.lookup(c, "MC")["ticker"] == "MC_US_EQ"
    for x in ("BTCUSDT", "BTC", "7203.T", "SAP.DE"):
        assert desk.lookup(c, x) is None


def test_compte_hors_euros_refuse(seeded, t212):
    t212.currency = "USD"
    with pytest.raises(CourtierError, match="euros"):
        linked()


def test_achat_confirme_une_seule_fois(seeded, t212):
    linked()
    p = desk.propose(seeded, "demo", "AAPL", "buy", "moi:1", amount=200)
    assert p["ok"], p
    assert t212.posts == 0  # rien ne part avant la confirmation
    o = desk.send(p["id"])
    assert o.status == "sent" and t212.posts == 1
    with pytest.raises(CourtierError, match="déjà"):
        desk.send(p["id"])
    assert desk.propose(seeded, "demo", "AAPL", "buy", "moi:1", amount=200)["id"] == p["id"]  # même demande, même ordre
    desk.sync("demo")
    assert orders()[0].status == "filled" and orders()[0].fill_qty > 0 and t212.posts == 1


def test_confirmations_simultanees(seeded, t212):
    import contextvars
    import threading
    linked()
    oid = desk.propose(seeded, "demo", "AAPL", "buy", "moi:1", amount=200)["id"]
    errs = []

    def go():
        try:
            desk.send(oid)
        except CourtierError as e:
            errs.append(e)
    ts = [threading.Thread(target=contextvars.copy_context().run, args=(go,)) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert t212.posts == 1 and len(errs) == 7


def test_reponse_perdue_jamais_renvoyee(seeded, t212):
    """Le courtier a exécuté l'ordre mais la réponse s'est perdue : il est retrouvé dans l'historique, pas renvoyé."""
    linked()
    t212.lose = True
    o = desk.send(desk.propose(seeded, "demo", "AAPL", "buy", "moi:1", amount=200)["id"])
    assert o.status == "unknown" and t212.posts == 1
    with session_scope() as s:
        assert not desk.gates(s)["live"][2]["ok"] and desk.engaged(s, "demo", {}) > 0  # compté comme engagé dans le doute
    t212.lose = False
    for _ in range(3):
        desk.sync("demo")
    assert orders()[0].status == "filled" and t212.posts == 1


def test_ordre_jamais_recu(seeded, t212):
    linked()
    with session_scope() as s:
        s.add(BrokerOrder(mode="demo", client_id="x", symbol="AAPL", ticker="AAPL_US_EQ", side="buy", quantity=1, amount_eur=100, origin="ia", status="unknown", sent_at=utcnow() - timedelta(hours=2)))
    desk.sync("demo")
    assert orders()[0].status == "rejected" and "jamais reçu" in orders()[0].error


@pytest.mark.parametrize("code,exc", [(500, Incertain), (408, Incertain), (400, CourtierError), (429, CourtierError), (401, CourtierError)])
def test_erreurs_classees(t212, code, exc):
    t212.fail = code
    with pytest.raises(exc) as e:
        desk.factory("demo", "a", "b").market("AAPL_US_EQ", 1)
    assert (type(e.value) is Incertain) == (exc is Incertain)


def test_plafonds(seeded, t212):
    linked(cap=400)
    assert not desk.propose(seeded, "demo", "AAPL", "buy", "moi:1", amount=150)["ok"]  # plus du quart du plafond
    for i in range(6):
        p = desk.propose(seeded, "demo", "AAPL", "buy", f"moi:a{i}", amount=100)
        if p["ok"]:
            desk.send(p["id"])
    assert t212.posts == 4
    with session_scope() as s:
        assert desk.engaged(s, "demo", {}) <= 400


def test_perte_du_jour_arrete_les_achats(seeded, t212):
    linked(cap=200)
    desk.send(desk.propose(seeded, "demo", "AAPL", "buy", "moi:1", amount=50)["id"])
    desk.sync("demo")
    with session_scope() as s:
        a = desk.account(s, "demo")
        a.day_start = a.snapshot["total"]
    t212.drop = 30
    desk.sync("demo")
    with session_scope() as s:
        assert desk.account(s, "demo").paused
    assert not desk.propose(seeded, "demo", "AAPL", "buy", "moi:2", amount=40)["ok"]
    assert desk.propose(seeded, "demo", "AAPL", "sell", "moi:3")["ok"]  # sortir reste toujours possible


def test_arret_d_urgence(seeded, t212):
    linked()
    oid = desk.propose(seeded, "demo", "AAPL", "buy", "moi:1", amount=100)["id"]
    desk.stop_all()
    with pytest.raises(CourtierError):
        desk.send(oid)
    assert t212.posts == 0 and orders()[0].status == "cancelled"


def test_proposition_expiree(seeded, t212):
    linked()
    oid = desk.propose(seeded, "demo", "AAPL", "buy", "moi:1", amount=100)["id"]
    with session_scope() as s:
        s.get(BrokerOrder, oid).expires_at = utcnow() - timedelta(seconds=1)
    with pytest.raises(CourtierError, match="expirée"):
        desk.send(oid)
    assert t212.posts == 0 and orders()[0].status == "expired"


def ia_trade(md, side="buy", sym="AAPL", n=1):
    with session_scope() as s:
        get_portfolio(s).ai_enabled = True
    p = md.providers["yahoo"].price(sym)
    Broker(md).execute(Order(sym, side, f"auto:{side}:{sym}:{n}", "auto", amount_eur=100, stop_loss=p * 0.94, strategy="trend", reason="Signal"))
    with session_scope() as s:
        for t in s.scalars(select(Trade)):
            t.executed_at -= timedelta(minutes=2)


def test_miroir_de_l_ia_virtuelle(seeded, t212):
    """L'IA décide sur le virtuel ; le compte démo suit, à l'échelle du plafond, une seule fois par décision."""
    ia_trade(seeded, sym="SPY", n=0)
    linked(cap=500)
    assert desk.mirror(seeded)["demo"]["copied"] == 0  # les décisions d'avant la liaison ne sont pas copiées
    t212.pos["AAPL_US_EQ"] = 3.0  # l'utilisateur possédait déjà des Apple
    ia_trade(seeded)
    assert desk.mirror(seeded)["demo"]["copied"] == 1 and t212.posts == 1
    assert desk.mirror(seeded)["demo"]["copied"] == 0 and t212.posts == 1
    o = orders()[0]
    assert o.origin == "ia" and o.amount_eur == pytest.approx(50, rel=0.05)  # 10 % du capital virtuel → 10 % du plafond
    with session_scope() as s:
        for t in s.scalars(select(Trade)):
            t.executed_at -= timedelta(hours=2)
    Broker(seeded).execute(Order("AAPL", "sell", "auto:sell:AAPL:1", "auto", reason="Fin"))
    desk.mirror(seeded)
    assert t212.pos["AAPL_US_EQ"] == pytest.approx(3.0)  # l'IA n'a vendu que ce qu'elle avait acheté


def test_argent_reel_verrouille(seeded, t212, auth):
    body = {"key": "k" * 12, "secret": "s" * 12, "cap_eur": 100, "adult": True, "phrase": "JE PEUX TOUT PERDRE"}
    r = auth.post("/api/broker/live/link", json=body)
    assert r.status_code == 422 and "démo" in r.json()["detail"]
    linked()
    with session_scope() as s:
        for i in range(10):
            s.add(BrokerOrder(mode="demo", client_id=f"p{i}", symbol="AAPL", ticker="AAPL_US_EQ", side="buy", quantity=1, amount_eur=1, origin="ia", status="filled", sent_at=utcnow() - timedelta(days=8)))
    assert auth.post("/api/broker/live/link", json=body | {"adult": False}).status_code == 422
    assert auth.post("/api/broker/live/link", json=body | {"phrase": "oui"}).status_code == 422
    assert auth.post("/api/broker/live/link", json=body).status_code == 200
    assert t212.made[-1][0] == "live"
    assert auth.put("/api/broker/live", json={"autopilot": True}).status_code == 409  # pas encore de preuves
    with session_scope() as s:
        desk.account(s, "live").autopilot = True  # même forcé en base, le verrou tient à l'envoi
    n = t212.posts
    ia_trade(seeded)
    desk.mirror(seeded)
    live = orders(mode="live")
    assert [o.status for o in live] == ["proposed"] and t212.posts == n + 1  # seul le compte démo a reçu l'ordre
    assert auth.post(f"/api/broker/orders/{live[0].id}/confirm").json()["status"] == "sent" and t212.posts == n + 2


def test_argent_reel_reserve_au_proprietaire_demo_ouverte_aux_abonnes(seeded, t212, auth):
    from app.security import COOKIE, create_session
    with session_scope() as s:
        s.add(User(id=2, email="lea@gmail.com", role="member", plan="pro", plan_until=utcnow() + timedelta(days=3)))
        s.flush()
        auth.cookies.set(COOKIE, create_session(s, s.get(User, 2), "x"))
    body = {"key": "k" * 12, "secret": "s" * 12, "cap_eur": 100, "adult": True, "phrase": "JE PEUX TOUT PERDRE"}
    for m, p in (("POST", "/live/link"), ("PUT", "/live"), ("POST", "/live/orders"), ("POST", "/live/sync")):
        r = auth.request(m, "/api/broker" + p, json=body if p.endswith("link") else {"symbol": "AAPL", "side": "buy", "amount_eur": 10, "order_id": "abcdefgh"} if p.endswith("orders") else {})
        assert r.status_code == 403 and "propriétaire" in r.json()["detail"], p
    with acting(2), pytest.raises(CourtierError, match="propriétaire"):
        desk.link("live", "k" * 12, "s" * 12, True, 100)
    assert auth.post("/api/broker/demo/link", json=body | {"adult": False, "phrase": ""}).status_code == 200
    d = auth.get("/api/broker").json()
    assert not d["owner"] and [a["mode"] for a in d["accounts"]] == ["demo"]
    with acting(2):
        p = desk.propose(seeded, "demo", "AAPL", "buy", "moi:1", amount=20)
        assert p["ok"] and desk.send(p["id"]).status == "sent"
    # Un abonnement terminé arrête aussi la reproduction des ordres.
    with session_scope() as s:
        s.get(User, 2).plan_until = utcnow() - timedelta(minutes=1)
    assert auth.post("/api/broker/demo/sync").status_code == 402


def test_panne_du_courtier_sans_effet_sur_le_moteur(seeded, t212):
    from app.engine.cycle import run_cycle
    linked()
    t212.fail = 503
    r = run_cycle(md=seeded)
    assert r["status"] == "ok" and "error" in r["stats"]["broker"]["demo"]
    with session_scope() as s:
        assert "503" in s.scalar(select(BrokerAccount)).error and s.get(Portfolio, 1)
