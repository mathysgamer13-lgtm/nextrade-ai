"""L'IA se renseigne sur plusieurs sites d'actualité."""
from datetime import timedelta

import httpx
from sqlalchemy import select

from app.data import news
from app.db import session_scope, utcnow
from app.models import Asset, NewsItem

RSS = """<?xml version="1.0"?><rss><channel>{}</channel></rss>"""
ITEM = "<item><title>{}</title><link>https://exemple.fr/{}</link><pubDate>{}</pubDate></item>"


def feed(*titles, days=0):
    from email.utils import format_datetime
    d = format_datetime(utcnow() - timedelta(days=days))
    return RSS.format("".join(ITEM.format(t, i, d) for i, t in enumerate(titles)))


def client(pages):
    def h(req):
        for k, v in pages.items():
            if k in str(req.url):
                return httpx.Response(200, text=v)
        return httpx.Response(503)
    return httpx.Client(transport=httpx.MockTransport(h))


def test_lexique():
    assert news.lexicon("Nvidia bondit après des bénéfices record") > 0.5
    assert news.lexicon("Tesla chute : enquête et rappel massif") < -0.5
    assert news.lexicon("Assemblée générale le 12 mars") == 0


def test_plusieurs_sources_sans_doublon_ni_vieux_titres(seeded):
    with session_scope() as s:
        a = s.get(Asset, "BTCUSDT")
        s.expunge(a)
    c = client({"yahoo.com": feed("Bitcoin surges to record"), "news.google.com": feed("Bitcoin surges to record - Les Échos", "Le bitcoin recule fortement - BFM"),
                "coindesk.com": feed("Ethereum upgrade delayed", "Bitcoin ETF inflows jump"), "cointelegraph.com": feed("Bitcoin miners hacked", days=9)})
    got = news.collect(a, c)
    titles = [x["title"] for x in got]
    assert "Bitcoin ETF inflows jump" in titles and "Ethereum upgrade delayed" not in titles  # hors sujet
    assert titles.count("Bitcoin surges to record") == 1 and "Bitcoin miners hacked" not in titles  # doublon, trop vieux
    assert {x["source"] for x in got} >= {"Yahoo Finance", "BFM", "coindesk.com"}


def test_panne_d_une_source_sans_effet(seeded):
    with session_scope() as s:
        a = s.get(Asset, "AAPL")
        s.expunge(a)
    assert [x["title"] for x in news.collect(a, client({"news.google.com": feed("Apple beats estimates - Reuters")}))] == ["Apple beats estimates"]


def test_mauvaises_nouvelles_retiennent_un_achat(seeded, monkeypatch):
    from app.trading.autotrader import Skips
    with session_scope() as s:
        for i, t in enumerate(("Bitcoin plonge après un piratage", "Enquête sur une fraude, le bitcoin chute")):
            s.add(NewsItem(symbol="BTCUSDT", title=t, url=f"https://x/{i}", source="Test", published_at=utcnow(), sentiment=news.lexicon(t), fetched_at=utcnow()))
    with session_scope() as s:
        m = news.mood(s, "BTCUSDT")
    assert m["count"] == 2 and m["score"] <= -0.5 and m["top"]["source"] == "Test"
    added = []
    monkeypatch.setattr(Skips, "add", lambda self, r, k, d: added.append(k))
    from app.trading.autotrader import run_entries
    from app.trading.broker import Broker
    from app.trading.valuation import get_portfolio

    from .test_engine import _signal
    with session_scope() as s:
        s.add(_signal(price=seeded.providers["binance"].price("BTCUSDT"), score=80))
        get_portfolio(s).ai_enabled = True
    from app.trading.autotrader import remembered
    assert run_entries(Broker(seeded), remembered(set())) == [] and "Mauvaises nouvelles" in added


def test_lecture_limitee_et_notee(seeded, monkeypatch):
    calls = []
    monkeypatch.setattr(news, "collect", lambda a, c=None: calls.append(a.symbol) or [{"title": "Apple jumps on strong growth", "url": f"https://x/{a.symbol}", "source": "S", "at": utcnow()}])
    assert news.refresh(["AAPL", "MSFT", "NVDA"], limit=2) == 2
    assert news.refresh(["AAPL", "MSFT", "NVDA"], limit=2) == 1  # les deux premiers viennent d'être lus
    with session_scope() as s:
        assert s.scalar(select(NewsItem).where(NewsItem.symbol == "AAPL")).sentiment > 0
    assert calls == ["AAPL", "MSFT", "NVDA"]


def test_fiche_et_discussion(auth, seeded):
    with session_scope() as s:
        s.add(NewsItem(symbol="AAPL", title="Apple bondit après des résultats record", url="https://x/a", source="Les Échos", published_at=utcnow(), sentiment=0.8, fetched_at=utcnow()))
    a = auth.get("/api/assets/AAPL").json()
    assert a["news"][0]["source"] == "Les Échos" and a["news_mood"]["count"] == 1


def test_les_pertes_des_autres_comptes_servent_a_tous(seeded):
    from app.brain.experience import resting
    from app.models import Lesson
    from app.tenant import acting
    for uid in (2, 3):
        with acting(uid), session_scope() as s:
            s.add(Lesson(trade_id=uid, at=utcnow() - timedelta(hours=uid), symbol="TSLA", market="stock", grp="classic", strategy="trend", regime="bull", won=False, pnl_eur=-5,
                         ret=-0.05, hours=10, tag="faux_signal", title="x", detail="x", entry_price=100 + uid, exit_price=95))
    with acting(1), session_scope() as s:
        r = resting(s, "TSLA", "stock")
        assert r and r[1] == 2
