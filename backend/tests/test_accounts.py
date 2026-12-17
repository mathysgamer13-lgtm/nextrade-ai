"""Plusieurs comptes : rien ne passe de l'un à l'autre. Connexion Google simulée, aucun appel réseau."""
import base64
import json
import time
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import delete, func, select, update

from app.app_settings import AccessSettings, RiskLimits, load, save
from app.config import get_settings
from app.db import Base, session_scope, utcnow
from app.engine.cycle import run_cycle
from app.models import (AuditLog, Decision, EquitySnapshot, Favorite, Invitation, MemoryEvent, Notification, Portfolio, Position, Trade, User)
from app.tenant import EVERYONE, NoTenant, Personal, acting
from app.trading.broker import Broker, Order
from app.trading.valuation import get_portfolio

ORIGIN = "https://nextrade.test"


@pytest.fixture
def google(monkeypatch):
    c = get_settings()
    monkeypatch.setattr(c, "google_client_id", "client.apps.googleusercontent.com")
    monkeypatch.setattr(c, "google_client_secret", "secret")
    monkeypatch.setattr(c, "public_url", ORIGIN)
    who, seen = {}, {}

    class Resp:
        status_code, headers = 200, {"content-type": "application/json"}

        def json(self):
            b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()  # noqa: E731
            return {"id_token": f"{b({'alg': 'RS256'})}.{b(who)}.sig"}

    def post(url, data=None, timeout=None):
        seen.update(url=url, data=data)
        return Resp()
    monkeypatch.setattr("app.api.google.httpx.post", post)

    def go(client, email, sub="1", change=None, state=None, **kw):
        r = client.get("/api/auth/google/start", follow_redirects=False)
        q = {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}
        who.clear()
        who.update({"iss": "https://accounts.google.com", "aud": "client.apps.googleusercontent.com", "exp": time.time() + 600, "nonce": q["nonce"], "sub": sub, "email": email,
                    "email_verified": True, "name": "Léa"} | (change or {}))
        r = client.get("/api/auth/google/callback", params={"state": state or q["state"], "code": "abc"} | kw, follow_redirects=False)
        return r.headers["location"], q, seen
    return go


def member(client, google, email="lea@gmail.com", sub="42"):
    with session_scope() as s:
        s.add(Invitation(email=email))
    client.cookies.clear()
    assert google(client, email, sub)[0] == "/"
    return client


# --- Google ------------------------------------------------------------------------
def test_google_absent_tant_que_non_configure(client):
    assert client.get("/api/auth/state").json()["google_enabled"] is False
    assert client.get("/api/auth/google/start", follow_redirects=False).status_code == 404


def test_invitation_puis_creation(auth, google):
    auth.cookies.clear()
    assert google(auth, "lea@gmail.com")[0] == "/?connexion=invitation"
    assert not auth.get("/api/auth/state").json()["authenticated"]
    member(auth, google, sub="1")
    me = auth.get("/api/auth/state").json()
    assert (me["email"], me["role"], me["name"], me["has_password"]) == ("lea@gmail.com", "member", "Léa", False)
    pf = auth.get("/api/portfolio").json()
    assert pf["equity"] == 1000 and pf["positions"] == []
    with acting(1), session_scope() as s:
        assert s.scalar(select(Notification).where(Notification.title == "Nouveau membre"))
    auth.post("/api/auth/logout")
    assert google(auth, "nouvelle-adresse@gmail.com", "1")[0] == "/"  # reconnue par son identifiant Google, même adresse changée
    assert auth.get("/api/auth/state").json()["email"] == "lea@gmail.com"


def test_echange_protege(auth, google):
    """PKCE, état, nonce, destinataire, émetteur, durée, adresse vérifiée."""
    auth.cookies.clear()
    with session_scope() as s:
        s.add(Invitation(email="lea@gmail.com"))
    _, q, seen = google(auth, "autre@gmail.com")
    import hashlib
    assert q["code_challenge"] == base64.urlsafe_b64encode(hashlib.sha256(seen["data"]["code_verifier"].encode()).digest()).rstrip(b"=").decode()
    assert q["redirect_uri"] == ORIGIN + "/api/auth/google/callback" == seen["data"]["redirect_uri"] and q["scope"] == "openid email profile"
    assert google(auth, "lea@gmail.com", state="faux")[0] == "/?connexion=expiree"
    for bad in ({"aud": "autre"}, {"iss": "https://pirate.example"}, {"exp": time.time() - 3600}, {"nonce": "x"}):
        assert google(auth, "lea@gmail.com", change=bad)[0] == "/?connexion=jeton", bad
    assert google(auth, "lea@gmail.com", change={"email_verified": False})[0] == "/?connexion=email"
    assert google(auth, "lea@gmail.com", code="", error="access_denied")[0] == "/?connexion=annulee"
    auth.cookies.set("nt_google", "e30.faux", path="/api/auth/google")
    assert auth.get("/api/auth/google/callback?state=a&code=b", follow_redirects=False).headers["location"] == "/?connexion=expiree"
    with session_scope() as s:
        assert s.scalar(select(func.count()).select_from(User)) == 1


def test_le_proprietaire_lie_son_compte(auth, google):
    assert google(auth, "perso@ailleurs.fr", "7")[0] == "/parametres?connexion=liee"
    auth.post("/api/auth/logout")
    assert google(auth, "perso@ailleurs.fr", "7")[0] == "/"
    me = auth.get("/api/auth/state").json()
    assert me["email"] == "moi@exemple.fr" and me["role"] == "owner" and me["google_linked"]


def test_adresse_identique_hors_gmail_non_fusionnee(auth, google):
    """Google n'est pas l'autorité de « exemple.fr » : reprendre le compte sans mot de passe serait un vol possible."""
    auth.cookies.clear()
    assert google(auth, "moi@exemple.fr", "9")[0] == "/?connexion=liaison"


def test_nombre_de_membres_limite(auth, google):
    with session_scope() as s:
        save(s, "access", AccessSettings(open=True, max_members=1))
    auth.cookies.clear()
    assert google(auth, "a@gmail.com", "1")[0] == "/"
    auth.cookies.clear()
    assert google(auth, "b@gmail.com", "2")[0] == "/?connexion=complet"


# --- Cloisonnement -------------------------------------------------------------------
def test_sans_compte_designe_tout_est_refuse():
    with acting(None), session_scope() as s:
        for m in (Position, Trade, Notification):
            with pytest.raises(NoTenant):
                s.scalars(select(m)).all()
        with pytest.raises(NoTenant):
            get_portfolio(s)


def test_filtre_automatique_partout(seeded):
    """Lecture, décompte, sous-requête, modification et suppression : le filtre s'applique sans y penser."""
    for uid in (1, 2):
        with acting(uid), session_scope() as s:
            s.add(Favorite(symbol="BTCUSDT" if uid == 1 else "ETHUSDT"))
            s.add(Notification(kind="x", title=f"n{uid}"))
            s.add(Decision(symbol="BTCUSDT", side="buy", origin="auto", outcome="skipped", reason=str(uid)))
    from app.models import Asset
    with acting(2), session_scope() as s:
        assert s.scalars(select(Favorite.symbol)).all() == ["ETHUSDT"]
        assert s.scalar(select(func.count()).select_from(Notification)) == 1
        assert s.scalars(select(Asset.symbol).where(Asset.symbol.in_(select(Favorite.symbol)))).all() == ["ETHUSDT"]
        assert s.scalars(select(Decision.reason).join(Asset, Asset.symbol == Decision.symbol)).all() == ["2"]
        s.execute(update(Notification).values(read=True))
        s.execute(delete(Decision))
        assert s.get(Favorite, (1, "BTCUSDT")) is None
    with acting(1), session_scope() as s:
        assert not s.scalar(select(Notification)).read and s.scalar(select(Decision)).reason == "1"
    with acting(EVERYONE), session_scope() as s:
        assert s.scalar(select(func.count()).select_from(Favorite)) == 2


def test_deux_personnes_aucune_fuite(auth, google, seeded):
    price = seeded.providers["binance"].price("BTCUSDT")
    order = {"symbol": "BTCUSDT", "side": "buy", "amount_eur": 120, "stop_loss": price * 0.96, "order_id": "commande-1"}
    mine = auth.post("/api/orders", json=order).json()
    auth.put("/api/favorites/ETHUSDT")
    auth.put("/api/settings/risk", json=auth.get("/api/settings").json()["risk"] | {"max_position": 0.3})
    auth.post("/api/engine/ai", json={"enabled": True})
    owner_cookie = auth.cookies["nt_session"]

    member(auth, google)
    assert auth.get("/api/portfolio").json()["cash"] == 1000 and auth.get("/api/trades").json()["total"] == 0
    assert auth.get("/api/assets?favorites=true").json()["items"] == [] and auth.get("/api/settings").json()["risk"]["max_position"] == 0.2
    assert not auth.get("/api/engine").json()["ai_enabled"] and auth.get("/api/assets/BTCUSDT").json()["position"] is None
    assert auth.get("/api/trades.csv").text.count("\n") == 1 and auth.get("/api/portfolio/equity").json() == []
    texts = [auth.get(f"/api/{u}").text for u in ("brain/decisions", "brain/memory", "activity", "lessons", "notifications", "audit", "status", "brain/markets", "backtests")]
    assert not any("moi@exemple.fr" in t or "IA activée" in t or "Ordre passé" in t for t in texts)
    assert auth.put("/api/positions/BTCUSDT/protection", json={"stop_loss": 1}).status_code == 422
    theirs = auth.post("/api/orders", json=order).json()  # même identifiant de commande : deux ordres distincts
    assert theirs["id"] != mine["id"] and auth.get("/api/trades").json()["total"] == 1
    assert auth.post("/api/portfolio/reset", json={"confirm": "REMETTRE A ZERO", "initial_cash": 500}).status_code == 200
    for m, p in (("GET", "/api/members"), ("POST", "/api/members/invitations"), ("PUT", "/api/members/access"), ("DELETE", "/api/members/1"), ("POST", "/api/strategies/versions/1/activate")):
        assert auth.request(m, p, json={"email": "x@y.fr"} if "invit" in p else {}).status_code == 403, p

    auth.cookies.clear()
    auth.cookies.set("nt_session", owner_cookie)
    pf = auth.get("/api/portfolio").json()
    assert len(pf["positions"]) == 1 and pf["equity"] > 999 and auth.get("/api/trades").json()["total"] == 1
    assert "ordre.buy" in auth.get("/api/audit").text
    assert not any(a["action"].startswith("ordre") and a["actor"] == "lea@gmail.com" for a in auth.get("/api/audit").json())


def test_le_moteur_s_occupe_de_chacun(seeded, monkeypatch):
    """Stops des deux comptes surveillés, même si l'un des deux provoque une erreur."""
    price = seeded.providers["binance"].price("BTCUSDT")
    for uid in (1, 2, 3):
        with acting(uid):
            Broker(seeded).execute(Order("BTCUSDT", "buy", "o", amount_eur=100, stop_loss=price * 0.96))
    seeded.providers["binance"].prices["BTCUSDT"] = price * 0.9
    seeded._quotes.clear()
    real = Broker.refresh_positions

    def flaky(self):
        from app.tenant import current_uid
        if current_uid() == 2:
            raise ValueError("compte abîmé")
        return real(self)
    monkeypatch.setattr(Broker, "refresh_positions", flaky)
    r = run_cycle(md=seeded)
    assert r["status"] == "error" and r["stats"]["positions"]["closed"] == ["BTCUSDT"]
    with acting(EVERYONE), session_scope() as s:
        assert s.scalars(select(Position.user_id)).all() == [2]
        assert sorted(s.scalars(select(Trade.user_id).where(Trade.origin == "stop_loss"))) == [1, 3]
        assert sorted(s.scalars(select(EquitySnapshot.user_id))) == [1, 2, 3]
        assert sorted(s.scalars(select(Notification.user_id).where(Notification.kind == "stop_loss"))) == [1, 3]


def test_suppression_complete_d_un_compte(auth, google, seeded):
    owner = auth.cookies["nt_session"]
    member(auth, google)
    price = seeded.providers["binance"].price("BTCUSDT")
    auth.post("/api/orders", json={"symbol": "BTCUSDT", "side": "buy", "amount_eur": 120, "stop_loss": price * 0.96, "order_id": "commande-1"})
    auth.post("/api/engine/ai", json={"enabled": True})
    auth.cookies.clear()
    auth.cookies.set("nt_session", owner)
    assert auth.delete("/api/members/1").status_code == 409
    m = auth.get("/api/members").json()
    assert [x["email"] for x in m["members"]] == ["moi@exemple.fr", "lea@gmail.com"] and m["redirect_uri"].endswith("/api/auth/google/callback")
    assert auth.delete("/api/members/2").status_code == 200
    with acting(EVERYONE), session_scope() as s:
        for k in Base.registry.mappers:
            if issubclass(k.class_, Personal):
                assert s.scalar(select(func.count()).select_from(k.class_).where(k.class_.user_id == 2)) == 0, k
        assert s.get(Portfolio, 2) is None and s.get(User, 2) is None and not s.scalar(select(MemoryEvent).where(MemoryEvent.user_id == 2))
        assert s.scalar(select(AuditLog).where(AuditLog.action == "membre.suppression"))
    auth.cookies.clear()
    assert google(auth, "lea@gmail.com", "42")[0] == "/?connexion=invitation"


def test_un_membre_supprime_son_compte(auth, google):
    member(auth, google)
    assert auth.post("/api/auth/delete", json={"confirm": "oui"}).status_code == 422
    assert auth.post("/api/auth/delete", json={"confirm": "SUPPRIMER MON COMPTE"}).status_code == 200
    assert not auth.get("/api/auth/state").json()["authenticated"]


def test_evenements_en_direct_reserves_a_leur_compte():
    import asyncio

    from app.engine.loop import Hub
    from app.events import emit, listeners, recent

    class Sock:
        def __init__(self):
            self.got = []

        async def send_text(self, t):
            self.got.append(json.loads(t))

    async def main():
        hub, a, b = Hub(), Sock(), Sock()
        hub.add(a, 1)
        hub.add(b, 2)
        try:
            with acting(None):
                emit("analysis", "Solana")
            with acting(1):
                emit("buy", "Achat : Pepe")
            await asyncio.sleep(0.05)
            assert [m["title"] for m in a.got] == ["Solana", "Achat : Pepe"] and [m["title"] for m in b.got] == ["Solana"]
            await hub.replay(b)
            assert [m["title"] for m in b.got[-1]["items"]] == ["Solana"]
        finally:
            listeners.clear()
    recent.clear()
    asyncio.run(main())
