import json
import re
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.config import Settings
from app.db import session_scope
from app.main import app
from app.models import AuditLog, Portfolio, Trade, User, UserSession

PUBLIC = {"/api/auth/state", "/api/auth/setup", "/api/auth/login", "/api/auth/logout", "/api/auth/google/start", "/api/auth/google/callback", "/api/health", "/api/engine/tick"}


def routes():
    spec = app.openapi()
    return [(m.upper(), p) for p, ops in spec["paths"].items() for m in ops]


def test_toutes_les_routes_exigent_une_connexion(client):
    n = 0
    for method, path in routes():
        if path in PUBLIC or not path.startswith("/api"):
            continue
        url = re.sub(r"\{[^}]+\}", "1", path)
        r = client.request(method, url, json={})
        assert r.status_code == 401, (method, path, r.status_code)
        n += 1
    assert n > 35


def test_code_d_installation_et_compte_unique(client):
    body = {"email": "a@b.fr", "password": "Emeraude-Nuit-42"}
    assert client.post("/api/auth/setup", json=body | {"setup_token": "faux"}).status_code == 403
    assert client.post("/api/auth/setup", json=body | {"setup_token": "jeton-installation", "password": "court"}).status_code == 422
    assert client.post("/api/auth/setup", json=body | {"setup_token": "jeton-installation"}).status_code == 200
    assert client.post("/api/auth/setup", json=body | {"setup_token": "jeton-installation", "email": "x@y.fr"}).status_code == 409


def test_mot_de_passe_hache_et_session_hachee(auth):
    with session_scope() as s:
        u = s.scalar(select(User))
        assert u.password_hash.startswith("$argon2id$") and "Emeraude" not in u.password_hash and u.email == "moi@exemple.fr"
        assert s.scalar(select(UserSession)).token_hash != auth.cookies["nt_session"]
    assert "Emeraude" not in auth.get("/api/audit").text


def test_force_brute_bloquee(auth):
    auth.cookies.clear()
    codes = [auth.post("/api/auth/login", json={"email": "moi@exemple.fr", "password": "x"}).status_code for _ in range(8)]
    assert codes == [401] * 6 + [429] * 2
    assert auth.post("/api/auth/login", json={"email": "moi@exemple.fr", "password": "Emeraude-Nuit-42"}).status_code == 429


def test_csrf(auth):
    h = {"X-Requested-With": ""}
    assert auth.post("/api/engine/ai", json={"enabled": True}, headers=h).status_code == 403
    assert auth.post("/api/engine/ai", json={"enabled": True}, headers={"Origin": "https://pirate.example"}).status_code == 403
    assert auth.post("/api/engine/ai", json={"enabled": True}, headers={"Origin": "http://testserver"}).status_code == 200


def test_deconnexion_et_changement_de_mot_de_passe(auth):
    old = auth.cookies["nt_session"]
    assert auth.post("/api/auth/password", json={"current": "Emeraude-Nuit-42", "new": "Saphir-Matin-77"}).status_code == 200
    assert auth.cookies["nt_session"] != old
    assert auth.get("/api/engine", headers={"Cookie": f"nt_session={old}"}, cookies={}).status_code in (200, 401)
    with session_scope() as s:
        assert s.scalar(select(func.count()).select_from(UserSession)) == 1
    auth.post("/api/auth/logout")
    assert auth.get("/api/engine").status_code == 401


def test_injection_sql_sans_effet(auth):
    for q in ("' OR 1=1 --", "%'; DROP TABLE users; --", "%%%", "_"):
        assert auth.get("/api/search", params={"q": q}).status_code == 200
        assert auth.get(f"/api/assets/{q}").status_code == 404
    with session_scope() as s:
        assert s.scalar(select(User))


@pytest.mark.parametrize("bad", [{"amount_eur": -5}, {"amount_eur": "NaN"}, {"amount_eur": 1e12}, {"amount_eur": None}, {"side": "short"}, {"extra": 1}, {"order_id": "a b"}, {"fraction": 2}])
def test_entrees_invalides(auth, bad):
    r = auth.post("/api/orders", json={"symbol": "BTCUSDT", "side": "buy", "amount_eur": 50, "order_id": "abcdefgh"} | bad)
    assert r.status_code == 422


def test_jeton_moteur(client, monkeypatch):
    started = []
    monkeypatch.setattr("app.api.system.run_cycle", lambda t: started.append(t))
    assert client.post("/api/engine/tick").status_code == 401
    assert client.post("/api/engine/tick", headers={"Authorization": "Bearer faux"}).status_code == 401
    r = client.post("/api/engine/tick", headers={"Authorization": "Bearer jeton-moteur", "X-Requested-With": ""})
    assert r.status_code == 202 and r.json()["status"] == "started"


def test_abonnement_push_refuse_les_adresses_arbitraires(auth):
    k = {"keys": {"p256dh": "B" * 87, "auth": "a" * 22}}
    for url in ("http://web.push.apple.com/x", "https://169.254.169.254/latest", "https://evil.com/push.apple.com", "https://push.apple.com.evil.com/x", "https://web.push.apple.com:8443/x"):
        assert auth.post("/api/push/subscribe", json={"endpoint": url} | k).status_code == 422, url
    assert auth.post("/api/push/subscribe", json={"endpoint": "https://web.push.apple.com/QGx"} | k).status_code == 200


def test_envoi_push_chiffre(auth, monkeypatch):
    """Chiffre réellement un message avec VAPID et vérifie la requête qui partirait vers Apple."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    import base64

    from app.cli import vapid
    from app.config import get_settings
    pub, priv = vapid()
    c = get_settings()
    monkeypatch.setattr(c, "vapid_public_key", pub); monkeypatch.setattr(c, "vapid_private_key", priv)
    b = lambda x: base64.urlsafe_b64encode(x).rstrip(b"=").decode()  # noqa: E731
    phone = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    auth.post("/api/push/subscribe", json={"endpoint": "https://web.push.apple.com/QGx", "keys": {"p256dh": b(phone), "auth": b(b"0" * 16)}})
    sent = []

    class Resp:
        status_code, text, headers = 201, "", {}

    import pywebpush
    monkeypatch.setattr(pywebpush.requests, "post", lambda url, data=None, headers=None, timeout=None, **k: sent.append((url, data, headers)) or Resp())
    r = auth.post("/api/push/test").json()
    assert r["sent"] == 1, r
    url, data, headers = sent[0]
    h = {k.lower(): v for k, v in headers.items()}
    assert url.startswith("https://web.push.apple.com") and b"NEXTRADE" not in data and h["content-encoding"] == "aes128gcm" and "vapid" in h["authorization"].lower()


def test_secrets_obligatoires_en_production():
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(environment="production", secret_key="dev-x")


def test_entetes_de_securite(client):
    h = client.get("/api/health").headers
    assert "default-src 'self'" in h["content-security-policy"] and h["x-frame-options"] == "DENY" and h["cache-control"] == "no-store"


def test_websocket_protege(auth):
    from starlette.websockets import WebSocketDisconnect
    with auth.websocket_connect("/api/ws") as ws:
        ws.send_text('{"type":"ping"}')
        assert json.loads(ws.receive_text())["type"] == "pong"
    with pytest.raises(WebSocketDisconnect):
        with auth.websocket_connect("/api/ws", headers={"Origin": "https://pirate.example"}) as ws:
            ws.receive_text()
    auth.cookies.clear()
    with pytest.raises(WebSocketDisconnect):
        with auth.websocket_connect("/api/ws") as ws:
            ws.receive_text()


def test_parcours_complet(auth, seeded):
    """Recherche, favori, fiche, aperçu, achat, protection, vente, historique, backtest, réglages."""
    assert auth.get("/api/search", params={"q": "hermes"}).json()["items"][0]["symbol"] == "RMS.PA"
    assert auth.put("/api/favorites/BTCUSDT").json() == {"favorite": True}
    assert [a["symbol"] for a in auth.get("/api/assets?favorites=true").json()["items"]] == ["BTCUSDT"]
    a = auth.get("/api/assets/BTCUSDT").json()
    assert a["quote"]["status"] == "live" and a["quote"]["provider"] == "binance" and a["favorite"]
    assert auth.get("/api/assets/AAPL").json()["quote"]["status"] == "delayed"  # jamais « live » pour Yahoo
    assert auth.post("/api/assets/BTCUSDT/analyse").json()["components"]
    c = auth.get("/api/assets/BTCUSDT/candles?interval=4h&bars=200").json()
    assert len(c["rows"]) == 200 and len(c["rows"][0]) == len(c["columns"])
    price = a["quote"]["price"]
    o = {"symbol": "BTCUSDT", "side": "buy", "amount_eur": 120, "stop_loss": price * 0.96, "order_id": "commande-1"}
    p = auth.post("/api/orders/preview", json=o).json()
    assert p["approved"], p
    with session_scope() as s:
        assert s.scalar(select(func.count()).select_from(Trade)) == 0  # l'aperçu n'exécute rien
    t = auth.post("/api/orders", json=o).json()
    assert t["id"] == auth.post("/api/orders", json=o).json()["id"]  # double appui sans conséquence
    r = auth.post("/api/orders", json=o | {"amount_eur": 900, "order_id": "commande-2"})
    assert r.status_code == 422 and any(not c["ok"] for c in r.json()["detail"]["checks"])
    pf = auth.get("/api/portfolio").json()
    assert pf["positions"][0]["managed_by"] == "manual" and abs(pf["equity"] - 1000) < 1
    assert auth.put("/api/positions/BTCUSDT/protection", json={"stop_loss": price * 0.9, "take_profit": price * 1.2}).status_code == 200
    risk = auth.get("/api/risk").json()
    assert risk["usage"]["positions"] == 1 and risk["correlation"]["matrix"] == [[1.0]]
    with session_scope() as s:
        from datetime import timedelta
        s.scalar(select(Trade)).executed_at -= timedelta(hours=1)
    v = auth.post("/api/orders", json={"symbol": "BTCUSDT", "side": "sell", "order_id": "commande-3"})
    assert v.status_code == 200 and v.json()["realized_pnl_eur"] is not None
    assert auth.get("/api/trades").json()["total"] == 2 and auth.get("/api/trades.csv").text.count("\n") == 3
    b = auth.post("/api/backtests", json={"symbol": "AAPL", "items": [{"strategy": "trend"}, {"strategy": "ma_cross", "params": {"fast": 10}}]})
    assert b.status_code == 200 and len(b.json()["results"]) == 2 and b.json()["benchmark"]["metrics"]["bars"] > 100
    assert auth.post("/api/backtests", json={"symbol": "AAPL", "items": [{"strategy": "trend", "params": {"channel": 1e9}}]}).status_code == 422
    for u in ("brain", "brain/memory", "brain/decisions", "brain/predictions", "brain/analyses", "brain/markets", "strategies", "strategies/trend/versions", "backtests", "notifications",
              "push", "status", "audit", "opportunities", "portfolio/equity", "settings", "engine", "auth/state", "assets?sort=score", "assets?sort=change&market=crypto"):
        r = auth.get(f"/api/{u}")
        assert r.status_code == 200, (u, r.text)
        json.loads(r.text, parse_constant=lambda x: pytest.fail(f"{u} contient {x}"))


def test_reglages_valides_et_journalises(auth):
    s0 = auth.get("/api/settings").json()
    assert auth.put("/api/settings/risk", json=s0["risk"] | {"max_position": 0.3}).json()["max_position"] == 0.3
    assert auth.put("/api/settings/risk", json=s0["risk"] | {"max_position": 5}).status_code == 422
    assert auth.put("/api/settings/auto", json=s0["auto"] | {"markets": ["lune"]}).status_code == 422
    assert any(a["action"] == "reglages.risk" for a in auth.get("/api/audit").json())


def test_suspension_et_rearmement(auth):
    assert auth.post("/api/engine/ai", json={"enabled": True}).json()["ai_enabled"]
    assert not auth.post("/api/engine/ai", json={"enabled": False}).json()["ai_enabled"]
    assert auth.post("/api/engine/rearm").status_code == 409
    with session_scope() as s:
        s.get(Portfolio, 1).halted = True
    assert not auth.post("/api/engine/rearm").json()["halted"]
    with session_scope() as s:
        assert s.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "ia.suspension")) == 1


def test_remise_a_zero_confirmee(auth):
    assert auth.post("/api/portfolio/reset", json={"confirm": "oui"}).status_code == 422
    assert auth.post("/api/portfolio/reset", json={"confirm": "REMETTRE A ZERO", "initial_cash": 2500}).status_code == 200
    assert auth.get("/api/portfolio").json()["equity"] == 2500


def test_aucun_secret_dans_l_interface():
    root = Path(__file__).parents[2] / "frontend"
    files = [p for d in ("src", "public", "dist") for p in (root / d).rglob("*") if p.suffix in (".ts", ".tsx", ".js", ".json", ".html")]
    if not files:
        pytest.skip("interface absente")
    txt = "\n".join(p.read_text(errors="ignore") for p in files)
    for w in ("SECRET_KEY", "VAPID_PRIVATE", "ENGINE_TOKEN", "DATABASE_URL", "postgresql://", "BACKUP_KEY"):
        assert w not in txt, w


def test_traversee_de_repertoire(client):
    for p in ("/../backend/app/config.py", "/..%2f..%2fbackend/.env", "/assets/../../backend/requirements.txt"):
        r = client.get(p)
        assert "pydantic" not in r.text and "fastapi" not in r.text


def test_mot_de_passe_de_base_a_part():
    from sqlalchemy.engine import make_url
    for url in ("postgresql://u.ref@hote:5432/postgres", "postgresql://u.ref:[YOUR-PASSWORD]@hote:5432/postgres"):
        c = Settings(database_url=url, database_password="p@ss:/#%é ")
        u = make_url(c.database_url)
        assert (u.drivername, u.username, u.password, u.host, u.port) == ("postgresql+psycopg", "u.ref", "p@ss:/#%é", "hote", 5432)
