"""Parler à l'IA, avec des phrases telles qu'on les écrit vraiment."""
import pytest
from sqlalchemy import func, select

from app.app_settings import Mandate, load, save
from app.brain.dialogue import Dialogue
from app.db import session_scope
from app.models import Position, Trade
from app.tenant import acting
from app.trading.valuation import get_portfolio


def ask(md, text):
    t = Dialogue(md).answer(text)
    with session_scope() as s:
        return t, load(s, "mandate"), load(s, "auto"), load(s, "risk")


@pytest.mark.parametrize("text,gain,dated", [
    ("j'aimerais que tu fasses un bénéfice de 50 euros", 50, False), ("Fais 100€ de bénéfice ce mois-ci", 100, True), ("je veux gagner 10 %", 100, False), ("objectif 1 500 € en 3 mois", 1500, True),
    ("essaie de gagner 20€ par semaine", 20, True), ("fais moi 5% de profit d'ici 2 semaines", 50, True)])
def test_objectif(seeded, text, gain, dated):
    t, m, *_ = ask(seeded, text)
    assert m.goal_eur == pytest.approx(gain) and bool(m.goal_by) == dated and m.goal_from == 1000
    said = " ".join(t.said)
    assert "garantir" in said or "ambitieux" in said  # jamais présenté comme une promesse


@pytest.mark.parametrize("text,check", [
    ("évite les cryptos", lambda m, a, r: "crypto" not in a.markets and len(a.markets) == 4),
    ("n'investis que dans les actions", lambda m, a, r: a.markets == ["stock"]),
    ("pas de forex stp", lambda m, a, r: "forex" not in a.markets),
    ("ne touche jamais à Tesla", lambda m, a, r: m.avoid == ["TSLA"]),
    ("évite Tesla et privilégie Apple", lambda m, a, r: m.avoid == ["TSLA"] and m.prefer == ["AAPL"]),
    ("j'aimerais que tu investisses dans l'or", lambda m, a, r: m.prefer == ["GC=F"]),
    ("investis surtout sur LVMH", lambda m, a, r: m.prefer == ["MC.PA"]),
    ("mise sur le bitcoin", lambda m, a, r: m.prefer == ["BTCUSDT"]),
    ("pas plus de 100 € par achat", lambda m, a, r: m.max_order_eur == 100),
    ("garde toujours 200 euros de côté", lambda m, a, r: m.reserve_eur == 200),
    ("sois plus prudent", lambda m, a, r: a.min_score == 60 and r.max_drawdown == 0.15),
    ("fonce, prends plus de risques", lambda m, a, r: a.min_score == 50 and r.max_drawdown == 0.3),
])
def test_consignes(seeded, text, check):
    t, m, a, r = ask(seeded, text)
    assert check(m, a, r), (t.said, m, a)
    assert t.said and not t.cards and (t.undo or text == "sois plus prudent")


def test_ordres_prepares_jamais_executes(seeded):
    for text, sym, amount in (("achète 50 € d'Apple", "AAPL", 50), ("mets 1 000 euros dans le bitcoin", "BTCUSDT", 1000), ("investis 80€ sur Airbus", "AIR.PA", 80)):
        t, m, *_ = ask(seeded, text)
        assert [(c["side"], c["symbol"], c["amount_eur"]) for c in t.cards] == [("buy", sym, amount)], text
        assert m == Mandate()
    with session_scope() as s:
        assert s.scalar(select(func.count()).select_from(Trade)) == 0
    assert "pas reconnu" in ask(seeded, "achète 50 € de zzzqqq")[0].said[0]
    assert not ask(seeded, "n'achète pas pour 50 € d'Apple")[0].cards
    assert "indice" in ask(seeded, "achète 50 € de CAC")[0].said[0]


def test_limite_de_montant_n_est_pas_un_achat(seeded):
    assert not ask(seeded, "achète au maximum 60 € par action")[0].cards


def test_pause_reprise_et_marques_de_politesse(seeded):
    ask(seeded, "vas-y reprends")
    with session_scope() as s:
        assert get_portfolio(s).ai_enabled
    ask(seeded, "stop, arrête tout")
    with session_scope() as s:
        assert not get_portfolio(s).ai_enabled
    for x in ("salut", "aide", "combien j'ai gagné ?", "qu'as-tu appris ?", "pourquoi tu n'achètes rien ?", "tu fais quoi en ce moment ?", "mes consignes", "que penses-tu d'Apple ?", "pourquoi as-tu acheté Pepe ?"):
        t, *_ = ask(seeded, x)
        assert t.said and "pas compris" not in t.said[0] and not t.undo, (x, t.said)
    assert "pas compris" in ask(seeded, "la couleur du ciel")[0].said[0]


def test_oublier(seeded):
    ask(seeded, "évite Tesla")
    ask(seeded, "fais 50€ de bénéfice")
    assert ask(seeded, "oublie Tesla")[1].avoid == []
    assert ask(seeded, "annule l'objectif")[1].goal_eur is None
    ask(seeded, "évite Tesla")
    assert ask(seeded, "oublie toutes mes consignes")[1] == Mandate()


def test_l_ia_respecte_les_consignes(seeded):
    from app.trading.autotrader import remembered, run_entries
    from app.trading.broker import Broker

    from .test_engine import _signal
    price = seeded.providers["binance"].price("BTCUSDT")
    with session_scope() as s:
        s.add(_signal(price=price, score=57))
        get_portfolio(s).ai_enabled = True
    b = Broker(seeded)

    def mandate(**k):
        with session_scope() as s:
            save(s, "mandate", Mandate(**k))
    mandate(avoid=["BTCUSDT"], prefer=[])
    assert run_entries(b, remembered(set())) == []
    mandate()
    assert run_entries(b, remembered(set())) == []  # 57 sur 60 exigés
    mandate(prefer=["BTCUSDT"], goal_eur=10, goal_from=900)
    assert run_entries(b, remembered(set())) == []  # objectif déjà atteint
    mandate(prefer=["BTCUSDT"], reserve_eur=985)
    assert run_entries(b, remembered(set())) == ["BTCUSDT"]
    with session_scope() as s:
        assert s.scalar(select(Trade)).notional_eur <= 15


def test_conversation_complete(auth, seeded):
    r = auth.post("/api/chat", json={"text": "évite les cryptos et achète 60 € d'Apple"}).json()
    ia = r["messages"][1]
    assert ia["can_undo"] and len(ia["cards"]) == 1
    assert "crypto" not in auth.get("/api/settings").json()["auto"]["markets"]
    c = auth.post(f"/api/chat/{ia['id']}/cards/0/confirm").json()["message"]["cards"][0]
    assert c["done"] and not c.get("failed"), c
    assert auth.post(f"/api/chat/{ia['id']}/cards/0/confirm").status_code == 409
    with session_scope() as s:
        p = s.scalar(select(Position))
        assert p.symbol == "AAPL" and p.stop_loss and p.managed_by == "manual"
    assert "crypto" in auth.post(f"/api/chat/{ia['id']}/undo").json()["mandate"]["markets"] and auth.post(f"/api/chat/{ia['id']}/undo").status_code == 409
    v = auth.post("/api/chat", json={"text": "vends tout"}).json()["messages"][1]["cards"]
    assert [(x["side"], x["symbol"]) for x in v] == [("sell", "AAPL")]
    assert len(auth.get("/api/chat").json()["messages"]) == 4
    with acting(2), session_scope() as s:
        from app.models import ChatMessage
        assert s.scalar(select(ChatMessage)) is None  # conversation privée
    assert auth.delete("/api/chat").status_code == 200 and auth.get("/api/chat").json()["messages"] == []
    assert auth.post("/api/chat", json={"text": "x" * 501}).status_code == 422


@pytest.mark.parametrize("text,cards", [
    ("investis 100 euros dans l'or et 50 euros dans Tesla", [("GC=F", 100), ("TSLA", 50)]),
    ("mets 20 euros dans le dogecoin, 30 € dans le bitcoin et 40 euros sur Airbus", [("DOGEUSDT", 20), ("BTCUSDT", 30), ("AIR.PA", 40)]),
    ("achète pour 30 balles de Dogecoin", [("DOGEUSDT", 30)]), ("achète 2 actions Apple", []), ("est-ce que je devrais acheter 50 € d'Apple ?", []), ("n'investis pas plus de 50 euros dans Tesla", [])])
def test_montants_et_actifs_bien_associes(seeded, text, cards):
    t, m, a, _ = ask(seeded, text)
    assert [(c["symbol"], c["amount_eur"]) for c in t.cards] == cards, t.said
    assert t.said and m == Mandate() and len(a.markets) == 5


@pytest.mark.parametrize("text,prefer", [("investis dans Nvidia et Microsoft", ["NVDA", "MSFT"]), ("mise sur le luxe", ["MC.PA", "RMS.PA", "KER.PA"]), ("mets tout sur le bitcoin", ["BTCUSDT"]),
                                         ("j'aimerais que tu investisses dans des entreprises françaises", ["MC.PA", "TTE.PA", "AIR.PA", "SAN.PA", "SU.PA"])])
def test_plusieurs_actifs_et_themes(seeded, text, prefer):
    t, m, *_ = ask(seeded, text)
    assert m.prefer == prefer
    assert "tout" not in text or "jamais tout" in t.said[0]


def test_que_ne_veut_pas_toujours_dire_seulement(seeded):
    assert len(ask(seeded, "j'aimerais que tu investisses dans la crypto")[2].markets) == 5
    assert ask(seeded, "n'achète que de la crypto")[2].markets == ["crypto"]


def test_phrase_longue_sans_rien_perdre(seeded):
    t, m, a, _ = ask(seeded, "j'aimerais que tu fasses 50 € de bénéfice ce mois-ci, privilégie Nvidia, garde 100 € de côté et évite les cryptos")
    assert m.goal_eur == 50 and m.prefer == ["NVDA"] and m.reserve_eur == 100 and "crypto" not in a.markets and len(t.said) == 4


def test_la_phrase_de_mathys(seeded):
    assert ask(seeded, "vends quand tu gagnes 10 %")[1].take_gain == 0.1
    assert not ask(seeded, "vends Tesla quand elle monte de 10 %")[0].cards
    t, m, *_ = ask(seeded, "J'aimerais que tu prenne l'initiative de vendre les action quand tu a atteint de bon benefice pour pouvoir investir plus etc et j'aimerais que tu t'arrete quand on aura atteint les 10000 euros du valeur du portefeuille")
    assert m.take_gain == 0.1 and m.goal_eur == pytest.approx(9000) and len(t.said) == 2, t.said
    assert ask(seeded, "encaisse tes bénéfices à 15 %")[1].take_gain == 0.15
    assert ask(seeded, "arrête de vendre au premier bénéfice, oublie l'encaissement")[1].take_gain is None
    ask(seeded, "encaisse tes bénéfices à 15 %")
    t, m, *_ = ask(seeded, "Oublie l'encaissement automatique des bénéfices à 10 %, décide toi-même quand vendre")
    assert m.take_gain is None and m.goal_eur and "pourcentage" in t.said[0]
    assert ask(seeded, "Oublie l'encaissement des bénéfices")[1].take_gain is None
    assert "déjà" in ask(seeded, "arrête-toi quand le portefeuille vaut 500 €")[0].said[0]


def test_encaissement_automatique(seeded):
    from app.trading.autotrader import run_exits
    from app.trading.broker import Broker, Order
    b = Broker(seeded)
    p = seeded.providers["binance"].price("BTCUSDT")
    with session_scope() as s:
        get_portfolio(s).ai_enabled = True
    b.execute(Order("BTCUSDT", "buy", "auto:x", "auto", amount_eur=100, stop_loss=p * 0.995, strategy="trend", reason="essai"))
    with session_scope() as s:
        save(s, "mandate", Mandate(take_gain=0.05))
        s.scalar(select(Position)).cost_eur = 80  # +25 %
        from datetime import timedelta
        for x in s.scalars(select(Trade)):
            x.executed_at -= timedelta(hours=2)
    assert run_exits(b, []) == ["BTCUSDT"]
    with session_scope() as s:
        assert s.scalar(select(Position)) is None and "encaissé" in s.scalars(select(Trade).order_by(Trade.id.desc())).first().reason


def test_modele_de_langage(seeded, monkeypatch):
    from app.brain import llm
    monkeypatch.setattr(llm, "enabled", lambda: True)
    plan = [{"type": "take_gain", "pct": None}, {"type": "goal", "target_value_eur": 10000}, {"type": "prefer", "theme": "luxe"}, {"type": "avoid", "assets": ["le bitcoin", "zzz"]},
            {"type": "markets", "market": "forex", "how": "no"}, {"type": "buy", "asset": "apple", "eur": 50}, {"type": "ask", "topic": "learned"}, {"type": "risk", "level": "Prudent"}]
    monkeypatch.setattr(llm, "translate", lambda text, ctx: plan)
    t, m, a, r = ask(seeded, "n'importe quelle phrase")
    assert m.take_gain == 0.1 and m.goal_eur == pytest.approx(9000) and m.prefer == ["MC.PA", "RMS.PA", "KER.PA"] and m.avoid == ["BTCUSDT"] and "forex" not in a.markets and a.min_score == 60
    assert [(c["symbol"], c["amount_eur"]) for c in t.cards] == [("AAPL", 50)] and t.undo
    with session_scope() as s:
        assert s.scalar(select(func.count()).select_from(Trade)) == 0  # le modèle ne passe aucun ordre
    # Réponse hors vocabulaire ou panne : les règles prennent le relais.
    monkeypatch.setattr(llm, "translate", lambda text, ctx: (_ for _ in ()).throw(TimeoutError("lent")))
    assert ask(seeded, "évite Tesla")[1].avoid == ["BTCUSDT", "TSLA"]
    monkeypatch.setattr(llm, "translate", lambda text, ctx: [{"type": "unsupported"}])
    assert "pas compris" in ask(seeded, "la couleur du ciel")[0].said[0]


def test_traduction_verifiee(monkeypatch):
    import httpx

    from app.brain import llm
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "llm_api_key", "k")
    seen = {}

    def reply(content):
        def h(req):
            seen["auth"], seen["body"] = req.headers["authorization"], req.content
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]}, request=req)
        return h
    for content, ok in (('{"actions":[{"type":"ai","on":false}]}', True), ('{"actions":[{"type":"send_money"}]}', False), ("pas du json", False), ('{"actions":[]}', False)):
        monkeypatch.setattr(httpx, "post", lambda url, h=reply(content), **k: h(httpx.Request("POST", url, headers=k["headers"], json=k["json"])))
        if ok:
            assert llm.translate("stop", "") == [{"type": "ai", "on": False}] and seen["auth"] == "Bearer k" and b"stop" in seen["body"]
        else:
            with pytest.raises(Exception):
                llm.translate("x", "")
