"""Abonnements : essai, lecture seule, mois offerts, formules, paiement Stripe simulé."""
import hashlib
import hmac
import json
import time
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app import abonnement as ab
from app.config import get_settings
from app.db import session_scope, utcnow
from app.models import PlanGift, User
from app.security import COOKIE, create_session


def member(client, email="lea@gmail.com", **kw):
    """Crée un membre comme le ferait la connexion Google, et ouvre sa session."""
    with session_scope() as s:
        u = User(id=(s.scalar(select(User.id).order_by(User.id.desc())) or 1) + 1, email=email, role="member", preferences={}, **kw)
        s.add(u)
        s.flush()
        ab.welcome(s, u)
        client.cookies.set(COOKIE, create_session(s, u, "test"))
        return u.id


def owner(client):
    with session_scope() as s:
        client.cookies.set(COOKIE, create_session(s, s.get(User, 1), "test"))


def expire(uid):
    with session_scope() as s:
        s.get(User, uid).plan_until = utcnow() - timedelta(minutes=1)


def test_essai_puis_lecture_seule(auth):
    uid = member(auth)
    st = auth.get("/api/auth/state").json()["plan"]
    assert st["active"] and st["plan"] == "pro" and st["source"] == "essai"
    assert auth.post("/api/chat", json={"text": "évite les cryptos"}).status_code == 200
    expire(uid)
    assert auth.get("/api/portfolio").status_code == 200  # il voit toujours tout
    for m, p, b in (("POST", "/api/chat", {"text": "salut"}), ("POST", "/api/orders", {}), ("PUT", "/api/settings/risk", {}), ("POST", "/api/engine/ai", {"enabled": True})):
        r = auth.request(m, p, json=b)
        assert r.status_code == 402 and "lecture seule" in r.json()["detail"], p
    assert auth.get("/api/billing").json()["status"]["active"] is False
    assert auth.post("/api/notifications/read", json={}).status_code != 402
    with session_scope() as s:
        u = s.get(User, uid)
        u.trial_used = True
        ab.welcome(s, u)  # l'essai ne se donne qu'une fois
        assert not ab.active(u)


def test_proprietaire_toujours_gratuit(auth):
    st = auth.get("/api/auth/state").json()["plan"]
    assert st["owner"] and st["active"] and st["backtest"] and st["capital"]
    assert auth.post("/api/billing/checkout", json={"plan": "pro"}).status_code == 409


def test_mois_offerts_avant_et_apres_inscription(auth):
    owner(auth)
    r = auth.post("/api/admin/gifts", json={"email": "Ami@Gmail.com", "plan": "elite", "months": 3})
    assert "inscription" in r.json()["message"]
    auth.post("/api/admin/gifts", json={"email": "ami@gmail.com", "plan": "elite", "months": 1})
    assert auth.get("/api/admin").json()["gifts"][0]["months"] == 4
    uid = member(auth, "ami@gmail.com")
    with session_scope() as s:
        u = s.get(User, uid)
        assert u.plan == "elite" and u.plan_source == "cadeau" and not u.trial_used and (u.plan_until - utcnow()).days >= 119
        assert s.get(PlanGift, "ami@gmail.com") is None
    owner(auth)
    auth.post("/api/admin/gifts", json={"email": "ami@gmail.com", "plan": "elite", "months": 2})
    with session_scope() as s:
        assert (s.get(User, uid).plan_until - utcnow()).days >= 179  # prolonge, ne remplace pas
    assert auth.post(f"/api/admin/members/{uid}/revoke").status_code == 200
    with session_scope() as s:
        assert not ab.active(s.get(User, uid))
    a = auth.get("/api/admin").json()
    assert a["stats"]["members"] == 1 and not a["payments"] and a["webhook"].endswith("/api/billing/webhook")


def test_admin_reserve_au_proprietaire(auth):
    member(auth)
    for m, p in (("GET", "/api/admin"), ("PUT", "/api/admin/plans"), ("POST", "/api/admin/gifts"), ("POST", "/api/admin/members/1/revoke")):
        assert auth.request(m, p, json={}).status_code == 403


def test_formules_et_limites(auth):
    owner(auth)
    p = auth.get("/api/admin").json()["plans"]
    p["essentiel"]["messages"], p["essentiel"]["price_eur"] = 2, 3.5
    assert auth.put("/api/admin/plans", json=p).status_code == 200
    uid = member(auth)
    with session_scope() as s:
        s.get(User, uid).plan = "essentiel"
    for _ in range(2):
        assert auth.post("/api/chat", json={"text": "salut"}).status_code == 200
    assert auth.post("/api/chat", json={"text": "salut"}).status_code == 429
    assert auth.post("/api/backtests", json={"symbol": "BTCUSDT", "items": [{"strategy": "trend"}]}).status_code == 402
    assert auth.post("/api/portfolio/reset", json={"confirm": "REMETTRE A ZERO", "initial_cash": 5000}).status_code == 402
    assert auth.post("/api/portfolio/reset", json={"confirm": "REMETTRE A ZERO"}).status_code == 200
    assert auth.get("/api/billing").json()["plans"]["essentiel"]["price_eur"] == 3.5


def test_moteur_ignore_les_comptes_sans_abonnement(auth, seeded):
    from app.engine.cycle import run_cycle
    from app.models import Portfolio
    uid = member(auth)
    with session_scope() as s:
        from app.tenant import acting
        with acting(uid):
            from app.trading.valuation import get_portfolio
            get_portfolio(s).ai_enabled = True
        s.get(Portfolio, 1).ai_enabled = True
    assert run_cycle(md=seeded)["stats"]["scan"]["accounts"] == 2
    expire(uid)
    assert run_cycle(md=seeded)["stats"]["scan"]["accounts"] == 1


# --- Stripe simulé ----------------------------------------------------------------------------
@pytest.fixture
def stripe(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "stripe_secret_key", "sk_test_x")
    monkeypatch.setattr(cfg, "stripe_webhook_secret", "whsec_x")
    calls, subs = [], {}

    def fake(method, url, data=None, **k):
        calls.append((method, url.removeprefix(ab.API), data))
        req = httpx.Request(method, url)
        if url.endswith("/checkout/sessions"):
            return httpx.Response(200, json={"url": "https://checkout.stripe.com/c/x"}, request=req)
        if "/subscriptions/" in url and method == "GET":
            return httpx.Response(200, json=subs[url.rsplit("/", 1)[1]], request=req)
        if "/subscriptions/" in url and method == "DELETE":
            return httpx.Response(200, json={"id": url.rsplit("/", 1)[1], "status": "canceled"}, request=req)
        if url.endswith("/billing_portal/sessions"):
            return httpx.Response(200, json={"url": "https://billing.stripe.com/p/x"}, request=req)
        return httpx.Response(404, json={"error": {"message": "inconnu"}}, request=req)
    monkeypatch.setattr(httpx, "request", fake)
    return calls, subs


def send(client, event, secret="whsec_x", t=None):
    body = json.dumps(event).encode()
    t = t or int(time.time())
    sig = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return client.post("/api/billing/webhook", content=body, headers={"stripe-signature": f"t={t},v1={sig}", "content-type": "application/json"})


def test_paiement_complet(auth, stripe):
    calls, subs = stripe
    uid = member(auth)
    r = auth.post("/api/billing/checkout", json={"plan": "elite", "waiver": True})
    assert r.json()["url"].startswith("https://checkout.stripe.com")
    d = calls[-1][2]
    assert d["line_items[0][price_data][unit_amount]"] == "1999" and d["subscription_data[metadata][plan]"] == "elite" and d["customer_email"] == "lea@gmail.com"
    end = int(time.time()) + 30 * 86400
    subs["sub_1"] = {"id": "sub_1", "status": "active", "customer": "cus_1", "metadata": {"uid": str(uid), "plan": "elite"}, "items": {"data": [{"current_period_end": end}]}}
    ev = {"type": "checkout.session.completed", "data": {"object": {"subscription": "sub_1", "customer": "cus_1"}}}
    auth.cookies.clear()
    assert send(auth, ev, secret="mauvais").status_code == 400
    assert send(auth, ev, t=int(time.time()) - 3600).status_code == 400
    assert send(auth, ev).status_code == 200
    with session_scope() as s:
        u = s.get(User, uid)
        assert u.plan == "elite" and u.plan_source == "stripe" and u.stripe_customer == "cus_1" and u.plan_until.timestamp() > end
    # Changement de formule : l'ancien abonnement est annulé, au prorata.
    subs["sub_2"] = {"id": "sub_2", "status": "active", "customer": "cus_1", "metadata": {"uid": str(uid), "plan": "pro"}, "current_period_end": end}
    send(auth, {"type": "checkout.session.completed", "data": {"object": {"subscription": "sub_2"}}})
    assert ("DELETE", "/subscriptions/sub_1", {"prorate": "true"}) in calls
    with session_scope() as s:
        assert s.get(User, uid).stripe_sub == "sub_2" and s.get(User, uid).plan == "pro"
    send(auth, {"type": "customer.subscription.deleted", "data": {"object": subs["sub_2"] | {"status": "canceled", "ended_at": int(time.time())}}})
    with session_scope() as s:
        assert not ab.active(s.get(User, uid)) and s.get(User, uid).stripe_sub == ""


def test_paiement_non_branche(auth):
    member(auth)
    r = auth.post("/api/billing/checkout", json={"plan": "pro", "waiver": True})
    assert r.status_code == 503 and "offrir" in r.json()["detail"]
    assert auth.post("/api/billing/webhook", content=b"{}", headers={"stripe-signature": "x"}).status_code in (403, 503)


def test_pages_legales_et_renonciation(auth):
    r = auth.get("/api/legal/cgu")
    assert r.status_code == 200 and "simulateur" in r.text and "4,99 €" in r.text and "à renseigner" in r.text
    owner(auth)
    assert auth.put("/api/admin/legal", json={"name": "Mathys <b>Test</b>", "status": "Micro-entreprise", "siret": "123", "address": "Paris", "email": "a@b.fr", "mediator": "CM2C"}).status_code == 200
    m = auth.get("/api/legal/mentions").text
    assert "Mathys &lt;b&gt;Test&lt;/b&gt;" in m and "<b>Test" not in m  # rien n'est interprété
    uid = member(auth)
    assert auth.put("/api/admin/legal", json={}).status_code == 403
    assert auth.post("/api/billing/checkout", json={"plan": "pro"}).status_code in (422, 503)
    auth.cookies.clear()
    assert auth.get("/api/legal/mentions").status_code == 200  # lisible sans compte
    assert uid
