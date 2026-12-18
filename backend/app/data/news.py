"""L'IA se renseigne : elle lit les titres d'actualité de plusieurs sites et en tire une humeur, de -1 à +1.

Sources gratuites, sans clé : Yahoo Finance et Google Actualités (flux RSS par actif), CoinDesk et Cointelegraph pour les cryptos.
Seuls le titre, la source, la date et le lien sont gardés : jamais le texte des articles.
La note de chaque titre vient du modèle de langage s'il est branché, sinon d'une liste de mots positifs et négatifs.
L'effet sur les décisions reste mesuré : une actualité ne suffit jamais à acheter, elle peut seulement retenir un achat ou hâter une sortie.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus

import httpx
from defusedxml import ElementTree
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import session_scope, utcnow
from ..models import Asset, NewsItem

log = logging.getLogger("nextrade.news")
UA = {"User-Agent": "Mozilla/5.0 (compatible; NextradeAI/2.0; lecture de titres)"}
CRYPTO_FEEDS = ["https://www.coindesk.com/arc/outboundfeeds/rss/", "https://cointelegraph.com/rss"]
GOOD = set("hausse bondit bond grimpe flambe envol record rebond benefice beneficiaire croissance depasse relevement releve rachat accord contrat succes optimisme "
           "achat surperforme upgrade beats beat surge surges soars soar jumps jump rally rallies record gains gain profit profits growth raises raised upgrade upgraded "
           "bullish outperform strong approval approved partnership wins buyback".split())
BAD = set("baisse chute plonge degringole recul recule perte pertes deficit avertissement abaisse abaissement enquete amende proces scandale faillite licenciements "
          "rappel piratage hack plainte sanction degradation pessimisme vente krach effondrement misses miss plunge plunges falls fall drops drop slump tumbles tumble "
          "loss losses warning downgrade downgraded lawsuit probe investigation fine fraud bankruptcy layoffs recall hacked exploit bearish weak cuts cut sell-off".split())


def _fold(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")


def lexicon(title: str) -> float:
    words = re.findall(r"[a-z\-]+", _fold(title))
    g, b = sum(w in GOOD for w in words), sum(w in BAD for w in words)
    return 0.0 if g == b else max(-1.0, min(1.0, (g - b) / (g + b) * min(1.0, 0.5 + 0.25 * (g + b))))


def _parse(xml: bytes, source: str) -> list[dict]:
    out = []
    for it in ElementTree.fromstring(xml).iter("item"):
        title, link = (it.findtext("title") or "").strip(), (it.findtext("link") or "").strip()
        if not title or not link.startswith("https://"):
            continue
        try:
            at = parsedate_to_datetime(it.findtext("pubDate") or "").astimezone(UTC)
        except (TypeError, ValueError):
            at = utcnow()
        src = (it.findtext("source") or source).strip()
        if " - " in title and source == "Google Actualités":
            title, src = title.rsplit(" - ", 1)
        out.append({"title": title[:300], "url": link[:600], "source": src[:80], "at": at})
    return out


def _get(client: httpx.Client, url: str, source: str) -> list[dict]:
    try:
        r = client.get(url, headers=UA, timeout=8, follow_redirects=True)
        r.raise_for_status()
        return _parse(r.content, source)
    except Exception as e:  # noqa: BLE001 : une source en panne ne bloque pas les autres
        log.info("Actualités %s : %s", source, str(e)[:120])
        return []


def collect(a: Asset, client: httpx.Client | None = None) -> list[dict]:
    """Titres récents (5 jours) qui parlent de l'actif, de toutes les sources, sans doublon."""
    c = client or httpx.Client()
    crypto = a.market == "crypto"
    base = a.symbol.removesuffix("USDT") if crypto else a.symbol
    short = re.sub(r"\b(inc|corp|corporation|sa|se|ag|plc|ltd|group|holdings?|co)\b\.?", "", a.name, flags=re.I).strip(" ,.")
    items = _get(c, f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={quote_plus(base + '-USD' if crypto else base)}&region=US&lang=en-US", "Yahoo Finance")
    lang = "hl=fr&gl=FR&ceid=FR:fr"
    items += _get(c, f"https://news.google.com/rss/search?q={quote_plus(chr(34) + short + chr(34) + (' crypto' if crypto else ' bourse'))}&{lang}", "Google Actualités")
    if crypto:
        words = {_fold(short), base.lower()}
        for url in CRYPTO_FEEDS:
            items += [x for x in _get(c, url, url.split("/")[2].removeprefix("www.")) if any(re.search(rf"\b{re.escape(w)}\b", _fold(x["title"])) for w in words if len(w) > 2)]
    seen, out, old = set(), [], utcnow() - timedelta(days=5)
    for x in sorted(items, key=lambda x: x["at"], reverse=True):
        k = _fold(x["title"])[:80]
        if k in seen or x["at"] < old:
            continue
        seen.add(k)
        out.append(x)
    return out[:12]


def score(a: Asset, items: list[dict]) -> list[float]:
    from ..brain import llm
    if items and llm.enabled():
        try:
            return llm.rate_news(a.name, [x["title"] for x in items])
        except Exception as e:  # noqa: BLE001 : sans modèle, la liste de mots prend le relais
            log.info("Notation des titres par le modèle impossible : %s", str(e)[:120])
    return [lexicon(x["title"]) for x in items]


def refresh(symbols: list[str], limit: int = 6, every: timedelta = timedelta(minutes=60)) -> int:
    """Relit les actualités des actifs qui n'ont pas été lus depuis `every`. Rend le nombre d'actifs relus."""
    now, done = utcnow(), 0
    with session_scope() as s:
        last = dict(s.execute(select(NewsItem.symbol, NewsItem.fetched_at).where(NewsItem.symbol.in_(symbols)).order_by(NewsItem.fetched_at)).all())
        todo = [s.get(Asset, x) for x in symbols if now - last.get(x, datetime(2000, 1, 1, tzinfo=UTC)) > every][:limit]
        s.expunge_all()
    with httpx.Client() as c:
        for a in todo:
            if a is None:
                continue
            items = collect(a, c)
            notes = score(a, items)
            with session_scope() as s:
                known = {u: r for u, r in s.execute(select(NewsItem.url, NewsItem).where(NewsItem.symbol == a.symbol)).all()}
                for x, n in zip(items, notes, strict=False):
                    if row := known.get(x["url"]):
                        row.fetched_at = now
                    else:
                        s.add(NewsItem(symbol=a.symbol, title=x["title"], url=x["url"], source=x["source"], published_at=x["at"], sentiment=float(n), fetched_at=now))
                if not items:  # rien de neuf : on note quand même la lecture pour ne pas reposer la question à chaque cycle
                    s.add(NewsItem(symbol=a.symbol, title="", url=f"lu:{now.isoformat()}", source="", published_at=now - timedelta(days=30), sentiment=0, fetched_at=now))
            done += 1
    return done


def mood(s: Session, symbol: str, hours: int = 48) -> dict:
    """Humeur des actualités récentes : les titres les plus récents comptent plus."""
    rows = list(s.scalars(select(NewsItem).where(NewsItem.symbol == symbol, NewsItem.title != "", NewsItem.published_at > utcnow() - timedelta(hours=hours))
                          .order_by(NewsItem.published_at.desc()).limit(12)))
    if not rows:
        return {"score": 0.0, "count": 0, "top": None}
    w = [0.5 ** ((utcnow() - r.published_at).total_seconds() / 86400) for r in rows]
    sc = sum(r.sentiment * x for r, x in zip(rows, w, strict=True)) / sum(w)
    top = max(rows, key=lambda r: abs(r.sentiment))
    return {"score": round(sc, 2), "count": len(rows), "top": {"title": top.title, "source": top.source, "url": top.url, "sentiment": top.sentiment}}


def latest(s: Session, symbol: str, n: int = 8) -> list[dict]:
    return [{"title": r.title, "source": r.source, "url": r.url, "at": r.published_at.isoformat(), "sentiment": r.sentiment}
            for r in s.scalars(select(NewsItem).where(NewsItem.symbol == symbol, NewsItem.title != "").order_by(NewsItem.published_at.desc()).limit(n))]


def clean(s: Session) -> None:
    from sqlalchemy import delete
    s.execute(delete(NewsItem).where(NewsItem.fetched_at < utcnow() - timedelta(days=14)))

