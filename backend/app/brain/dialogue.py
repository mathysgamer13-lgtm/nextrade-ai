"""Parler à l'IA. Compréhension du français par règles, sans service extérieur : rien de ce qui est écrit ne quitte le serveur.

Une consigne est appliquée aussitôt et peut être annulée. Un ordre d'achat ou de vente n'est jamais passé sans confirmation.
Aucune consigne ne peut desserrer les limites de risque au-delà des profils proposés dans l'application.
"""
from __future__ import annotations

import calendar
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..app_settings import AutoSettings, Mandate, RiskLimits, load, save
from ..data.service import MarketData
from ..db import session_scope, utcnow
from ..models import Analysis, Asset, Decision, Favorite, Lesson, Position, Trade
from ..tenant import current_uid
from ..trading.risk import eur, pct
from ..trading.valuation import get_portfolio, valuate
from . import experience, llm
from .market import latest_analyses
from .strategies import STRATEGIES

log = logging.getLogger("nextrade.dialogue")
PROFILES = {  # identiques à ceux de l'écran Auto Trader
    "prudent": (dict(risk_per_trade=0.01, max_position=0.2, max_exposure=0.8, max_daily_loss=0.03, max_drawdown=0.15), 60),
    "équilibré": (dict(risk_per_trade=0.02, max_position=0.25, max_exposure=0.9, max_daily_loss=0.05, max_drawdown=0.2), 55),
    "dynamique": (dict(risk_per_trade=0.045, max_position=0.3, max_exposure=0.95, max_daily_loss=0.08, max_drawdown=0.3), 50),
}
MARKETS = {"crypto": r"cryptos?|cryptomonnaies?", "stock": r"actions?|bourse", "etf": r"etfs?|trackers?", "forex": r"forex|devises?|monnaies?", "commodity": r"matieres? premieres?"}
MNAMES = {"crypto": "les cryptos", "stock": "les actions", "etf": "les ETF", "forex": "les devises", "commodity": "les matières premières"}
ALIAS = {"bitcoin": "BTCUSDT", "btc": "BTCUSDT", "ethereum": "ETHUSDT", "ether": "ETHUSDT", "eth": "ETHUSDT", "solana": "SOLUSDT", "dogecoin": "DOGEUSDT", "ripple": "XRPUSDT", "cardano": "ADAUSDT", "pepe": "PEPEUSDT",
         "google": "GOOGL", "alphabet": "GOOGL", "facebook": "META", "meta": "META", "apple": "AAPL", "tesla": "TSLA", "nvidia": "NVDA", "microsoft": "MSFT", "amazon": "AMZN", "lvmh": "MC.PA", "total": "TTE.PA",
         "totalenergies": "TTE.PA", "airbus": "AIR.PA", "sanofi": "SAN.PA", "schneider": "SU.PA", "or": "GC=F", "petrole": "CL=F", "gaz": "NG=F", "ble": "ZW=F", "mais": "ZC=F", "soja": "ZS=F", "cafe": "KC=F",
         "cacao": "CC=F", "sucre": "SB=F", "coton": "CT=F", "cuivre": "HG=F", "s&p 500": "SPY", "s&p": "SPY", "sp500": "SPY", "nasdaq": "QQQ", "cac 40": "^FCHI", "cac40": "^FCHI", "cac": "^FCHI", "msci world": "IWDA.AS", "monde": "IWDA.AS"}
THEMES = [  # quelques grands noms par thème, limités aux actifs réellement suivis
    (r"francais\w*|france|paris\b", "les grandes entreprises françaises", ["MC.PA", "TTE.PA", "AIR.PA", "SAN.PA", "SU.PA"]),
    (r"\bluxe\b", "le luxe", ["MC.PA", "RMS.PA", "KER.PA"]),
    (r"intelligence artificielle|\bl'ia\b|\bpuces?\b|semi[- ]?conducteurs?", "l'intelligence artificielle et les puces", ["NVDA", "MSFT", "GOOGL", "ASML.AS"]),
    (r"\btech\w*|gafam?|silicon", "la technologie", ["QQQ", "AAPL", "MSFT", "NVDA"]),
    (r"energie|petroli\w+", "l'énergie", ["XLE", "TTE.PA", "SHEL.L"]),
    (r"\bsante\b|pharma\w*|medicaments?", "la santé", ["SAN.PA", "NOVN.SW", "AZN.L"]),
    (r"\bmonde entier|mondial\w*|diversifi\w*", "la bourse mondiale", ["IWDA.AS", "VT"]),
    (r"metaux|metal precieux", "les métaux", ["GC=F", "SI=F", "HG=F"]),
    (r"cereales|agricol\w*|agriculture", "les matières agricoles", ["ZW=F", "ZC=F", "ZS=F"]),
]
VERBS = r"achete[rsz]?|prends|prendre|investi(?:s|r|sses?|ssez)?|mets?|mettre|mettes|place[rs]?"
STOP = set("le la les l un une des de du d en dans sur et ou a au aux mon ma mes ton ta tes ce cette ces je tu il elle on que qui quoi pour par avec plus pas ne n me te se m t s y moi toi lui tout tous toute "
           "toutes euros euro eur action actions acheter achete achetes vendre vends vend investir investis mets mettre met prends prendre jamais evite eviter arrete stop surtout aussi maintenant stp svp plait argent "
           "privilegie favorise mise miser concentre penses pense avis analyse analyser pourquoi as tu est ai chose rien crypto cryptos etf etfs bourse position positions moitie quart ia autant possible veux voudrais "
           "aimerais faire fais fait beaucoup investisses fasses entreprises entreprise grandes bonnes societes societe mon argent laisse tomber truc oublie enleve annule retire supprime".split())


def plain(t: str) -> str:
    """Minuscules sans accents, « 30 balles » en euros, « 2 millions » en chiffres."""
    t = re.sub(r"\b(balles?|boules?|eur|euro)\b", "euros", fold(t))
    t = re.sub(r"(\d+(?:[.,]\d+)?)\s*millions?\b(?:\s*d')?", lambda m: f"{float(m.group(1).replace(',', '.')) * 1e6:.0f} ", t)
    t = re.sub(r"(\d+)\s*(?:mille|milliers?)\b", lambda m: f"{int(m.group(1)) * 1000}", t)
    t = re.sub(r"\bdoubl(?:e|er|es) (?:mon|le|ton|mes) (?:argent|capital|mise|sous)", "gagner 100 %", t)
    # « 100 € dans l'or et 50 € dans Tesla » : deux ordres, le verbe est sous-entendu au second.
    if re.search(rf"\b(?:{VERBS})\b", t):
        t = re.sub(r"(?:,| et| puis)\s+(?=\d[\d \u202f]*(?:[.,]\d+)?\s*(?:€|euros)\s*(?:de|d'|dans|sur|en)\b)", "; achete ", t)
    return t


def fold(t: str) -> str:
    t = unicodedata.normalize("NFD", t.lower().replace("’", "'").replace("œ", "oe"))
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


NUM = r"(\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?)\s*(k\b)?"


def de(name: str) -> str:
    return ("d'" if fold(name)[0] in "aeiouh" else "de ") + name


def listing(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " et " + xs[-1]


def number(m: re.Match, i: int = 1) -> float:
    v = float(re.sub(r"[ \u00a0\u202f]", "", m.group(i)).replace(",", "."))
    return v * 1000 if m.group(i + 1) else v


@dataclass
class Turn:
    said: list[str] = field(default_factory=list)
    cards: list[dict] = field(default_factory=list)
    undo: dict = field(default_factory=dict)


class Dialogue:
    def __init__(self, md: MarketData):
        self.md = md

    # --- Repérage d'un actif --------------------------------------------------------
    def asset(self, t: str) -> Asset | None:
        for k in sorted(ALIAS, key=len, reverse=True):
            # « argent » seul désigne presque toujours la monnaie, « or » n'est reconnu qu'avec un article.
            pat = r"\b(?:l'|d'|de l'|en )or\b" if k == "or" else rf"(?<![\w&]){re.escape(k)}(?![\w])"
            if re.search(pat, t):
                with session_scope() as s:
                    if a := s.get(Asset, ALIAS[k]):
                        return a
        words = [w for w in re.findall(r"[a-z0-9&.\-=^]{2,}", t) if w not in STOP and not re.fullmatch(r"[\d.]+", w)]
        with session_scope() as s:
            for w in words:
                up = w.upper().strip(".")
                for cand in (up, up + "USDT"):
                    if (a := s.get(Asset, cand)) and (len(w) > 2 or cand == up):
                        return a
            for w in words:
                if len(w) >= 4:
                    # Début de mot dans le nom : « airbus », « schneider », « berkshire ».
                    rows = [a for a in s.scalars(select(Asset).where(Asset.active, or_(Asset.name.ilike(f"{w}%"), Asset.name.ilike(f"% {w}%"))).order_by(Asset.turnover_eur.desc().nulls_last()).limit(3))]
                    if rows:
                        return rows[0]
        long = [w for w in words if len(w) >= 4]
        if long:
            from ..data import universe
            found, _ = universe.search(self.md, " ".join(long[:3]), 5)
            with session_scope() as s:
                for x in found:
                    a = s.get(Asset, x)
                    if a and any(fold(a.name).find(w) >= 0 for w in long):
                        return a
        return None

    def assets(self, t: str) -> list[Asset]:
        """Tous les actifs cités : « Nvidia, Apple et Microsoft »."""
        out: dict[str, Asset] = {}
        for part in re.split(r",|\bet\b|\bou\b|\bni\b", t):
            if a := self.asset(part):
                out.setdefault(a.symbol, a)
        return list(out.values())

    @staticmethod
    def theme(t: str) -> tuple[str, list[Asset]] | None:
        for pat, label, syms in THEMES:
            if re.search(pat, t):
                with session_scope() as s:
                    rows = {a.symbol: a for a in s.scalars(select(Asset).where(Asset.symbol.in_(syms), Asset.active))}
                return label, [rows[x] for x in syms if x in rows]
        return None

    @staticmethod
    def market(t: str) -> str | None:
        return next((k for k, p in MARKETS.items() if re.search(rf"\b(?:{p})\b", t)), None)

    # --- Point d'entrée ---------------------------------------------------------------
    def answer(self, text: str) -> Turn:
        out = Turn()
        with session_scope() as s:
            before = {"mandate": load(s, "mandate").model_dump(), "auto": load(s, "auto").model_dump(), "risk": load(s, "risk").model_dump(), "ai": get_portfolio(s).ai_enabled}
        question = "?" in text
        if llm.enabled():
            try:
                acts = llm.translate(text, self.context())
            except Exception as e:  # noqa: BLE001 : toute panne du modèle renvoie aux règles
                log.warning("Modèle de langage indisponible : %s", str(e)[:200])
                acts = None
            if acts:
                for a in acts:
                    try:
                        self.act(a, text, out)
                    except (KeyError, TypeError, ValueError):
                        continue
                if out.said or out.cards:
                    return self.finish(out, before)
        parts = [p.strip() for p in re.split(r"[;\n!]|\.(?=\s|$)|\?|(?:,\s*(?:et |puis |mais )?|\s(?:et|puis|mais) )(?=(?:j'aimerais|je veux|je voudrais|aussi |n'|ne |evit|garde|achet|vend|invest|pas plus|privil|favoris|mise |arret|mets|sois|prend|fais|jamais|laisse|oublie|concentre))", plain(text)) if p.strip()]
        for p in parts[:6]:
            self.one(p, question, out)
        return self.finish(out, before)

    def finish(self, out: Turn, before: dict) -> Turn:
        if out.cards and out.cards[0]["side"] == "buy":
            out.said.append("Rien n'est acheté tant que vous n'avez pas confirmé.")
        if not out.said:
            out.said.append("Je n'ai pas compris cette demande. Je sais suivre un objectif de gain, des actifs à privilégier ou à éviter, un montant maximal, une réserve, un niveau de risque, préparer un achat ou une vente, "
                            "et expliquer ce que je fais.")
        with session_scope() as s:
            after = {"mandate": load(s, "mandate").model_dump(), "auto": load(s, "auto").model_dump(), "risk": load(s, "risk").model_dump(), "ai": get_portfolio(s).ai_enabled}
        if after != before:
            out.undo = {k: v for k, v in before.items() if after[k] != v}
        return out

    def one(self, t: str, q: bool, out: Turn) -> None:
        say = out.said.append
        has = lambda p: re.search(p, t)  # noqa: E731
        if has(r"^(aide|help|menu)\b|que (peux|sais)[- ]tu|tu (peux|sais) faire quoi|comment (ca marche|te parler)"):
            return say("Dites-moi par exemple : « fais 50 € de bénéfice ce mois-ci », « évite les cryptos », « privilégie Apple », « pas plus de 100 € par achat », « garde 200 € de côté », « sois prudent », « achète 50 € de Tesla », "
                       "« pourquoi as-tu acheté Pepe ? » ou « qu'as-tu appris ? ».")
        if has(r"\b(oublie|annule|enleve|retire|supprime)\b"):
            return self.forget(t, say)
        if has(r"mes consignes|mes (demandes|instructions)|que t'ai[- ]je dit|rappelle"):
            return say(self.recap())
        if has(r"\b(pourquoi)\b"):
            return say(self.why(t))
        if has(r"\b(appris|apprends|apprend|lecons?|erreurs?)\b"):
            return say(self.learned())
        if has(r"(que|tu) (penses|pense|crois)|ton avis|\banalyse\b|parle[- ]moi d|faut[- ]il|dois[- ]je|(?:je )?devrais|bonne idee|bon moment|\b(?:va|vont) (?:\w+ )?(?:monter|baisser|exploser|descendre|chuter|grimper)"):
            if a := self.asset(t):
                return say(self.opinion(a) + (" Personne ne sait si son cours va monter ou baisser." if q or has(r"\b(va|vont)\b") else ""))
            return say("Personne ne peut prévoir le marché, moi non plus. Demandez-moi mon avis sur un actif précis, par exemple « que penses-tu d'Apple ? ».")
        if has(r"\b(combien|bilan|ou en|resultats?|meilleure? positions?|performance)\b") and not has(r"\b(objectif|achete|vends?)\b"):
            return say(self.status())
        if has(r"(quel|quoi).*\bobjectif"):
            return say(self.recap())
        if has(r"que (fais|fait)|tu fais quoi|en ce moment|quoi de neuf"):
            return say(self.doing())
        if has(r"benefices?|gains?|profits?|gagne|plus-value") and has(r"\b(vend\w*|encaiss\w*|prends?|prendre|recupere\w*|securise\w*)\b") and not self.asset(re.sub(r"\b(actions?|positions?)\b", " ", t)):
            m = has(r"(\d+(?:[.,]\d+)?)\s*(?:%|pour ?cent)")
            return self.take_gain(float(m.group(1).replace(",", ".")) if m else None, say)
        if (m := has(rf"{NUM}\s*(?:€|euros)?")) and has(r"valeur|vaut|vaudra|portefeuille|capital|atteint|atteindre|arrive a|arrete[- ]toi|t'arretes?|stop a|jusqu'a") and has(r"atteint|atteindre|arrive|arrete|vaut|vaudra|jusqu'a|stop|objectif|monte|amene"):
            return self.goal(t, number(m), False, say, target=True)
        if has(r"\b(quand|des que|lorsque|si)\b(?! possible| tu peux)") and has(rf"\b(?:vends?|vendre|{VERBS})\b"):
            return say("Je ne sais pas retenir un ordre avec une condition. Je juge déjà moi-même chaque position à chaque passage : je vends quand la tendance se retourne, j'encaisse une partie quand le mouvement s'essouffle et je relève mon stop à mesure que le gain grandit.")
        if has(rf"pas plus de|maximum|au plus") and has(NUM) and (a := self.asset(re.sub(NUM, " ", t))):
            return say(f"Je ne sais pas fixer un plafond pour {a.name} seulement. Je peux limiter tous mes achats, par exemple « pas plus de {number(has(NUM)):.0f} € par achat », ou éviter {a.name}.")
        # Consignes chiffrées, avant les ordres : « pas plus de 100 € par achat » n'est pas un achat.
        if (m := has(rf"(?:pas plus de|maximum|max|au plus|limite\w*(?: a)?)\D{{0,12}}{NUM}")) and has(r"par (achat|action|ordre|position|actif|investissement)|a la fois|chaque|sur (une|un) (seul|seule|meme)|maximum|max\b"):
            return self.put(say, max_order_eur=max(1.0, number(m)), text=f"Compris : jamais plus de {eur(number(m))} par achat.")
        if (m := has(rf"(?:garde|laisse|conserve|reserve|mets?)\D{{0,20}}{NUM}\s*(?:€|euros?|eur)?")) and has(r"garde|laisse|conserve|reserve|de cote"):
            return self.put(say, reserve_eur=number(m), text=f"Compris : je laisse toujours {eur(number(m))} de côté, sans les investir.")
        if (has(r"\b(benefices?|gagner?|gagnes|gains?|profits?|objectif|rapporte[rs]?|fais|fait|faire|fasses)\b") or has(r"\b(veux|voudrais|aimerais)\b.*\b(?:par|chaque) (?:jour|semaine|mois|an)")) and (m := has(rf"{NUM}\s*(%|pour ?cent|€|euros?|$)")) and not has(r"\b(achete|vends?|acheter|vendre)\b"):
            return self.goal(t, number(m), m.group(3) in ("%", "pourcent", "pour cent"), say)
        # Ordres : préparés, jamais exécutés ici.
        if has(r"\b(vends?|vendre|revends?|solde|liquide)\b") and not has(r"\b(ne|n'|pas|jamais)\b"):
            return self.sell(t, say, out)
        if has(rf"\b(?:{VERBS})\b") and (m := has(rf"{NUM}\s*(?:€|euros?)")) and not has(r"\b(ne|n'|pas|jamais|plus)\b"):
            a = self.asset(t[:m.start()] + " " + t[m.end():])
            if a:
                if not a.tradable:
                    return say(f"{a.name} est un indice : il ne s'achète pas directement. Demandez-moi plutôt un ETF qui le suit.")
                out.cards.append({"side": "buy", "symbol": a.symbol, "name": a.name, "amount_eur": number(m), "market": a.market})
                return say(f"J'ai préparé l'achat de {eur(number(m))} {de(a.name)}.")
            if not self.market(t):
                return say("Je n'ai pas reconnu l'actif. Donnez-moi son nom exact ou son symbole, par exemple AIR.PA pour Airbus.")
        if has(r"\b(?:plus (?:souvent|d'achats|actif|active)|n'achetes? (?:rien|pas assez))\b"):
            return say("J'achète seulement quand un signal est assez solide. Pour que je sois moins exigeante, dites « sois dynamique » : il y aura plus d'achats, mais aussi des pertes plus fortes.")
        if has(r"\b(prudent\w*|moins de risques?|pas (?:trop )?de risques?|ne perds? pas|sans perdre|calme|doucement|securise|sans risque)\b"):
            return self.profile("prudent", say)
        if has(r"\b(equilibre\w*|modere\w*)\b"):
            return self.profile("équilibré", say)
        if has(r"\b(agressi\w*|dynamique|plus de risques?|fonce|audacieu\w*|risque tout|a fond)\b"):
            return self.profile("dynamique", say)
        neg = has(r"\b(evite\w*|jamais|n'achete|n'investis|ne touche|arrete (?:les?|la|l'|d|avec)|stop (?:les?|la|aux?)|laisse tomber|ignore|fuis)\b|\bpas (?:de|d'|dans|sur|en|les?|la|aux?)\b|\bplus (?:de|d') ?(?!risque)")
        only = has(r"\b(uniquement|seulement|exclusivement|juste)\b|\bn(?:e |').*\bque\b|\bque (?:des|de la|les?|la|dans|sur|en)\b")
        if has(rf"\b(?:{VERBS})\b") and has(r"\b(\d+|une|deux|trois|quatre|cinq|dix) (?:actions?|parts?|titres?)\b") and not neg and (a := self.asset(t)):
            return say(f"Je passe les ordres en euros, pas en nombre de titres. Pour quel montant ? Par exemple « achète 50 € {de(a.name)} ».")
        mk = self.market(t)
        if mk and (neg or only or has(r"\b(investi\w*|privilegie\w*|achete\w*|mise\w*|concentre\w*|aime\w*|va sur|reprends)\b")):
            return self.markets(mk, "only" if only else "no" if neg else "yes", say)
        if has(r"\b(arrete|stop|pause|suspen\w+|desactive|coupe)\b") and not mk:
            return self.ai(False, say)
        if has(r"\b(reprend\w*|reactive|active|relance|redemarre|demarre|lance[- ]toi|vas[- ]y|c'est parti)\b") and not mk:
            return self.ai(True, say)
        th = self.theme(t)
        if neg and (found := th[1] if th else self.assets(t)):
            return self.avoid(found, say)
        if not th and not neg and has(r"\bachete[rsz]?\b") and not has(r"surtout|souvent|plutot|regulierement|priorite") and (a := self.asset(t)):
            return say(f"Pour quel montant ? Par exemple « achète 50 € {de(a.name)} ». Si vous voulez plutôt que je choisisse le bon moment, dites « privilégie {a.name} ».")
        if (has(rf"\b(?:{VERBS}|privilegie\w*|favorise\w*|concentre\w*|mise\w*|aime\w*|interesse\w*|regarde|surveille|suis|veux|va sur)\b")) and (found := th[1] if th else self.assets(t)):
            return self.prefer(found, say, th[0] if th else "", bool(has(r"\btout\b")))
        if has(r"^(salut|bonjour|bonsoir|coucou|hello|yo|merci|ok|d'accord|super|cool)\b"):
            return say("Je vous écoute. Dites-moi ce que vous voulez, ou demandez « aide ».")
        if not out.said and not out.cards and len(t) < 60 and (a := self.asset(t)):
            say(f"Que voulez-vous faire avec {a.name} ? Dites par exemple « privilégie {a.name} », « évite {a.name} », « achète 50 € {de(a.name)} » ou « que penses-tu {de(a.name)} ? ».")

    # --- Modèle de langage --------------------------------------------------------------
    def context(self) -> str:
        with session_scope() as s:
            names = list(s.scalars(select(Asset.name).join(Position, Position.symbol == Asset.symbol)))
        return "positions ouvertes : " + (", ".join(names) or "aucune") + ". Résumé des consignes : " + self.recap()

    def act(self, a: dict, text: str, out: Turn) -> None:
        say, k = out.said.append, a["type"]
        num = lambda x: float(x) if x not in (None, "") else None  # noqa: E731
        found = lambda: (self.theme(fold(a["theme"])) or (None, []))[1] if a.get("theme") else [x for n in a.get("assets") or [] if (x := self.asset(fold(str(n))))]  # noqa: E731
        if k == "goal":
            d = int(a["days"]) if a.get("days") else None
            if a.get("target_value_eur"):
                return self.set_goal(num(a["target_value_eur"]), "target", d, say)
            return self.set_goal(num(a.get("gain_pct") or a.get("gain_eur")), "pct" if a.get("gain_pct") else "eur", d, say)
        if k == "take_gain":
            return self.take_gain(num(a.get("pct")), say)
        if k in ("prefer", "avoid"):
            xs = found()
            if not xs:
                return say("Je n'ai pas reconnu l'actif. Donnez-moi son nom exact ou son symbole, par exemple AIR.PA pour Airbus.")
            th = self.theme(fold(a["theme"]))[0] if a.get("theme") and self.theme(fold(a["theme"])) else ""
            return self.prefer(xs, say, th, bool(a.get("everything"))) if k == "prefer" else self.avoid(xs, say)
        if k == "markets":
            if a["market"] not in MNAMES or a["how"] not in ("only", "no", "yes"):
                raise ValueError
            return self.markets(a["market"], a["how"], say)
        if k == "max_order":
            return self.put(say, max_order_eur=max(1.0, num(a["eur"])), text=f"Compris : jamais plus de {eur(num(a['eur']))} par achat.")
        if k == "reserve":
            return self.put(say, reserve_eur=max(0.0, num(a["eur"])), text=f"Compris : je laisse toujours {eur(num(a['eur']))} de côté, sans les investir.")
        if k == "risk":
            lvl = {"prudent": "prudent", "equilibre": "équilibré", "dynamique": "dynamique"}[fold(a["level"])]
            return self.profile(lvl, say)
        if k == "ai":
            return self.ai(bool(a["on"]), say)
        if k == "buy":
            x, amount = self.asset(fold(str(a["asset"]))), num(a.get("eur"))
            if x is None:
                return say("Je n'ai pas reconnu l'actif. Donnez-moi son nom exact ou son symbole, par exemple AIR.PA pour Airbus.")
            if not amount or amount <= 0:
                return say(f"Pour quel montant ? Par exemple « achète 50 € {de(x.name)} ».")
            if not x.tradable:
                return say(f"{x.name} est un indice : il ne s'achète pas directement. Demandez-moi plutôt un ETF qui le suit.")
            out.cards.append({"side": "buy", "symbol": x.symbol, "name": x.name, "amount_eur": round(amount, 2), "market": x.market})
            return say(f"J'ai préparé l'achat de {eur(amount)} {de(x.name)}.")
        if k == "sell":
            frac = {0.25: "le quart", 0.5: "la moitie"}.get(num(a.get("fraction")) or 1.0, "")
            return self.sell(f"vends {frac} {'tout' if fold(str(a.get('asset'))) in ('all', 'tout') else fold(str(a.get('asset')))}", say, out)
        if k == "forget":
            w = a.get("what")
            return self.forget({"goal": "objectif", "reserve": "reserve", "max_order": "maximum", "take_gain": "encaisser benefice", "all": "toutes"}.get(w) or fold(str(a.get("asset") or "")), say)
        if k == "ask":
            topic, x = a.get("topic"), a.get("asset")
            fx = fold(str(x)) if x else ""
            if topic == "opinion" and x and (y := self.asset(fx)):
                return say(self.opinion(y))
            if topic == "why":
                return say(self.why(fx or "rien"))
            if topic in ("status", "learned", "doing", "recap"):
                return say(getattr(self, topic)())
            return self.one("aide", False, out)
        if k == "unsupported":
            # Le modèle ne rédige rien : les règles répondent, ou disent qu'elles n'ont pas compris.
            return self.one(plain(text), "?" in text, out)

    # --- Consignes ----------------------------------------------------------------------
    def put(self, say, text: str, **kw) -> None:
        with session_scope() as s:
            save(s, "mandate", Mandate(**(load(s, "mandate").model_dump() | kw)))
        say(text)

    @staticmethod
    def days(t: str) -> int | None:
        if m := re.search(r"(?:en|dans|sous|d'ici)\s*(?:les? )?(\d+)\s*(jours?|semaines?|mois|ans?)", t):
            return int(m.group(1)) * {"j": 1, "s": 7, "m": 30, "a": 365}[m.group(2)[0]]
        if m := re.search(r"(?:par|ce|cette|en un|en une|d'ici (?:un|une)|dans (?:un|une))\s*(jour|semaine|mois|annee|an)\b", t):
            return {"jour": 1, "semaine": 7, "mois": 30, "annee": 365, "an": 365}[m.group(1)]
        if re.search(r"aujourd'hui|demain", t):
            return 1
        if m := re.search(r"fin (?:du|de la|de l'|de) ?(semaine|mois|annee)", t):
            d = utcnow().date()
            return max(1, {"semaine": 6 - d.weekday(), "mois": calendar.monthrange(d.year, d.month)[1] - d.day, "annee": (d.replace(month=12, day=31) - d).days}[m.group(1)])
        return None

    def goal(self, t: str, v: float, percent: bool, say, target: bool = False) -> None:
        self.set_goal(v, "pct" if percent else "target" if target else "eur", self.days(t), say)

    def set_goal(self, v: float, kind: str, days: int | None, say) -> None:
        with session_scope() as s:
            now = valuate(s).equity
        gain = now * v / 100 if kind == "pct" else v - now if kind == "target" else v
        if kind == "target" and gain <= 0:
            return say(f"Le portefeuille vaut déjà {eur(now)}, au-dessus de {eur(v)}. Donnez-moi une valeur plus haute.")
        if gain <= 0:
            return say("Donnez-moi un objectif positif.")
        by = (utcnow() + timedelta(days=days)).date().isoformat() if days else ""
        rate = gain / max(now, 1)
        self.put(lambda _: None, "", goal_eur=round(gain, 2), goal_from=round(now, 2), goal_set=utcnow().date().isoformat(), goal_by=by)
        head = f"Objectif noté : atteindre {eur(v)}, soit {eur(gain)} de gain" if kind == "target" else f"Objectif noté : {eur(gain)} de gain"
        txt = head + f", {pct(rate) if rate < 10 else f'{rate:.0f} fois'} {'du' if rate < 10 else 'le'} capital actuel" + (f", d'ici le {'/'.join(reversed(by.split('-')))}" if by else "") + ". Une fois atteint, j'arrête d'acheter et je vous préviens. "
        yearly = (1 + rate) ** (365 / days) - 1 if days and rate < 5 else None
        if yearly is not None and yearly > 0.5 or rate > 0.5:
            txt += "Soyons francs : c'est très ambitieux. Sur le long terme, la bourse mondiale rapporte en moyenne moins de 10 % par an. Je ne prendrai pas plus de risques pour y arriver, car c'est ainsi qu'on perd tout."
        else:
            txt += "C'est un cap, pas une promesse : je ne peux garantir aucun gain, et je ne prendrai pas plus de risques pour y arriver."
        say(txt)

    def take_gain(self, p: float | None, say) -> None:
        p = min(500.0, max(1.0, p or 10.0))
        self.put(say, take_gain=p / 100, text=f"Compris : dès qu'une de mes positions gagne {p:.0f} %, je la vends pour encaisser le bénéfice et le réinvestir ailleurs. "
                 "Un bénéfice encaissé tôt est souvent plus petit : dites-moi un autre pourcentage si vous voulez.")

    def profile(self, name: str, say) -> None:
        risk, score = PROFILES[name]
        with session_scope() as s:
            save(s, "risk", RiskLimits(**(load(s, "risk").model_dump() | risk)))
            save(s, "auto", AutoSettings(**(load(s, "auto").model_dump() | {"min_score": score})))
        say(f"Profil {name} activé : {pct(risk['risk_per_trade'])} du capital au plus perdu par position si le stop est touché, et arrêt automatique à {pct(risk['max_drawdown'])} de perte totale.".replace("+", "")
            + (" Les pertes peuvent être fortes avec ce profil." if name == "dynamique" else ""))

    def markets(self, mk: str, how: str, say) -> None:
        with session_scope() as s:
            auto = load(s, "auto")
            cur = [mk] if how == "only" else [m for m in auto.markets if m != mk] if how == "no" else sorted({*auto.markets, mk})
            if not cur:
                return say(f"{MNAMES[mk].capitalize()} sont le seul marché autorisé : dites-moi d'abord où investir à la place.")
            save(s, "auto", AutoSettings(**(auto.model_dump() | {"markets": cur})))
        say({"only": f"Compris : je n'achète plus que {MNAMES[mk]}.", "no": f"Compris : je n'achète plus {MNAMES[mk]}.", "yes": f"Compris : je peux acheter {MNAMES[mk]}."}[how]
            + (" Les positions déjà ouvertes restent gérées jusqu'à leur vente." if how != "yes" else ""))

    def avoid(self, found: list[Asset], say) -> None:
        syms, names = [a.symbol for a in found], listing([a.name for a in found])
        with session_scope() as s:
            m = load(s, "mandate")
            m.avoid, m.prefer = list(dict.fromkeys([*m.avoid, *syms]))[-60:], [x for x in m.prefer if x not in syms]
            save(s, "mandate", m)
            held = s.scalar(select(Position.id).where(Position.symbol.in_(syms)).limit(1))
        say(f"Compris : je n'achète plus {names}." + (" La position ouverte reste gérée ; demandez-moi de la vendre si vous voulez en sortir." if held else ""))

    def prefer(self, found: list[Asset], say, theme: str = "", everything: bool = False) -> None:
        ok = [a for a in found if a.tradable]
        if not ok:
            return say(f"{found[0].name} est un indice : je ne peux pas l'acheter directement. Citez-moi un ETF qui le suit.")
        syms = [a.symbol for a in ok]
        with session_scope() as s:
            m, auto, risk = load(s, "mandate"), load(s, "auto"), load(s, "risk")
            m.prefer, m.avoid = list(dict.fromkeys([*(x for x in m.prefer if x not in syms), *syms]))[-12:], [x for x in m.avoid if x not in syms]
            save(s, "mandate", m)
            for x in syms:
                if not s.get(Favorite, (current_uid(), x)):
                    s.add(Favorite(symbol=x))
            off = sorted({MNAMES.get(a.market, "ce marché") for a in ok if a.market not in auto.markets})
            an = latest_analyses(s, syms, 7, light=True).get(syms[0]) if len(syms) == 1 else None
        one = len(ok) == 1
        say((f"Pour {theme}, je mets en priorité {listing([a.name for a in ok])}. " if theme else f"Compris : {listing([a.name for a in ok])} {'passe' if one else 'passent'} en priorité. ")
            + "Je les analyse plus souvent et j'exige un peu moins de points pour acheter, mais il me faut toujours un vrai signal.".replace("les analyse", "l'analyse" if one else "les analyse")
            + (f" Je ne mets jamais tout sur un seul actif : {risk.max_position:.0%} du capital au maximum, pour qu'une seule chute ne vous ruine pas.".replace("%", " %") if everything else "")
            + (f" Dernière analyse : {an.score:.0f}/100." if an else "") + (f" Attention, vous m'avez interdit {listing(off)} : dites-moi si je peux en acheter." if off else ""))

    def forget(self, t: str, say) -> None:
        with session_scope() as s:
            m = load(s, "mandate")
            if re.search(r"encaiss|automatique|\d+ ?%|premier bon", t):
                m.take_gain, txt = None, "Je ne vends plus à un pourcentage fixé : je décide moi-même, d'après la tendance, quand encaisser et quand sortir."
            elif re.search(r"objectif|benefice|gain", t):
                m.goal_eur, m.goal_by, m.goal_set, m.goal_from, txt = None, "", "", 0.0, "Objectif effacé."
            elif re.search(r"reserve|cote", t):
                m.reserve_eur, txt = 0, "Réserve effacée : tout le capital peut être investi."
            elif re.search(r"limite|maximum|max|plafond|par achat", t):
                m.max_order_eur, txt = None, "Montant maximal par achat effacé."
            elif re.search(r"\btout\b|toutes|consignes|ce que je", t):
                m, txt = Mandate(), "Toutes vos consignes sont effacées. Les marchés autorisés et le niveau de risque ne changent pas."
            else:
                a = self.asset(t)
                if a is None or a.symbol not in m.prefer + m.avoid:
                    return say("Je ne trouve pas cette consigne. Demandez « mes consignes » pour les voir.")
                m.prefer, m.avoid, txt = [x for x in m.prefer if x != a.symbol], [x for x in m.avoid if x != a.symbol], f"Consigne sur {a.name} effacée."
            save(s, "mandate", m)
        say(txt)

    def ai(self, on: bool, say) -> None:
        with session_scope() as s:
            get_portfolio(s).ai_enabled = on
        say("Je reprends la main : j'achète et je vends sur le portefeuille virtuel." if on else "Je m'arrête : plus aucun achat ni vente de ma part. Vos stops et objectifs restent surveillés.")

    # --- Ordres ---------------------------------------------------------------------------------
    def sell(self, t: str, say, out: Turn) -> None:
        frac = 0.5 if re.search(r"moitie", t) else 0.25 if re.search(r"quart", t) else 1.0
        with session_scope() as s:
            names = dict(s.execute(select(Position.symbol, Asset.name).join(Asset, Asset.symbol == Position.symbol)).all())
        if not names:
            return say("Il n'y a aucune position à vendre.")
        a = None if re.search(r"\b(tout|toutes|tous)\b", t) and not self._names(t, names) else self._names(t, names) or self.asset(t)
        if a is None and not re.search(r"\b(tout|toutes|tous)\b", t):
            return say("Quelle position voulez-vous vendre ? Vous avez " + ", ".join(names.values()) + ".")
        syms = [a if isinstance(a, str) else a.symbol] if a is not None else list(names)
        if syms[0] not in names:
            return say("Vous n'avez pas cet actif en portefeuille.")
        out.cards += [{"side": "sell", "symbol": x, "name": names[x], "fraction": frac} for x in syms]
        say(f"J'ai préparé {'la vente' if len(syms) == 1 else f'{len(syms)} ventes'}{' de la moitié' if frac == 0.5 else ' du quart' if frac == 0.25 else ''}. Confirmez pour l'exécuter.")

    @staticmethod
    def _names(t: str, names: dict[str, str]) -> str | None:
        return next((x for x, n in names.items() if fold(n).split()[0] in t.split() or fold(x).replace("usdt", "") in t.split()), None)

    # --- Réponses -------------------------------------------------------------------------------------
    def recap(self) -> str:
        with session_scope() as s:
            m, auto = load(s, "mandate"), load(s, "auto")
            names = dict(s.execute(select(Asset.symbol, Asset.name).where(Asset.symbol.in_(m.prefer + m.avoid))).all())
            got = valuate(s).equity - m.goal_from
        rows = []
        if m.goal_eur:
            rows.append(f"gagner {eur(m.goal_eur)} ({eur(got)} pour l'instant)")
        if m.prefer:
            rows.append("privilégier " + ", ".join(names.get(x, x) for x in m.prefer))
        if m.avoid:
            rows.append("éviter " + ", ".join(names.get(x, x) for x in m.avoid))
        if m.max_order_eur:
            rows.append(f"{eur(m.max_order_eur)} au plus par achat")
        if m.reserve_eur:
            rows.append(f"{eur(m.reserve_eur)} toujours de côté")
        if m.take_gain:
            rows.append(f"encaisser chaque position à +{m.take_gain * 100:.0f} %")
        rows.append("acheter parmi " + ", ".join(MNAMES[x] for x in auto.markets))
        return "Vos consignes : " + " ; ".join(rows) + "."

    def status(self) -> str:
        with session_scope() as s:
            pf, v, m = get_portfolio(s), valuate(s), load(s, "mandate")
            n = s.scalar(select(func.count()).select_from(Trade).where(Trade.side == "sell")) or 0
            best = max(v.items, key=lambda i: i["pnl"], default=None)
            name = s.get(Asset, best["position"].symbol).name if best else ""
        txt = f"Le capital virtuel vaut {eur(v.equity)}, soit {eur(v.equity - pf.initial_cash)} depuis le départ ({pct(v.equity / pf.initial_cash - 1)}) et {pct(v.day_return)} aujourd'hui. "
        txt += f"{len(v.items)} position{'s' if len(v.items) > 1 else ''} ouverte{'s' if len(v.items) > 1 else ''}, {n} vente{'s' if n > 1 else ''} faite{'s' if n > 1 else ''}."
        if best and best["pnl"] > 0:
            txt += f" La meilleure : {name}, {eur(best['pnl'])}."
        if m.goal_eur:
            txt += f" Objectif rempli à {max(0, (v.equity - m.goal_from) / m.goal_eur) * 100:.0f} %."
        return txt

    def doing(self) -> str:
        with session_scope() as s:
            on = get_portfolio(s).ai_enabled
            rows = list(s.execute(select(Decision, Asset.name).join(Asset, Asset.symbol == Decision.symbol).order_by(Decision.at.desc()).limit(3)))
            n = s.scalar(select(func.count()).select_from(Analysis).where(Analysis.created_at > utcnow().replace(hour=0, minute=0, second=0))) or 0
        verb = {"executed": "", "rejected": " (refusé)", "skipped": " (écarté)"}
        txt = f"{'Je surveille les marchés et j’investis quand un signal est assez solide' if on else 'Je suis suspendue : j’observe sans acheter'}. {n} analyse{'s' if n > 1 else ''} aujourd'hui."
        return txt + (" Dernières décisions : " + " ; ".join(f"{'achat' if d.side == 'buy' else 'vente'} {x}{verb[d.outcome]}, {d.reason[:90]}" for d, x in rows) + "." if rows else "")

    def why(self, t: str) -> str:
        a = self.asset(t)
        with session_scope() as s:
            q = select(Decision, Asset.name).join(Asset, Asset.symbol == Decision.symbol).order_by(Decision.at.desc())
            if a:
                rows = list(s.execute(q.where(Decision.symbol == a.symbol).limit(3)))
                if rows:
                    d = next((d for d, _ in rows if d.outcome == "executed"), rows[0][0])
                    v = {"executed": "acheté" if d.side == "buy" else "vendu", "rejected": "voulu acheter, mais le contrôle des risques a refusé", "skipped": "écarté"}[d.outcome]
                    return f"J'ai {v} {a.name} le {d.at:%d/%m à %H:%M} UTC. Raison : {d.reason}." + (f" Score {d.score:.0f}/100." if d.score else "")
                an = latest_analyses(s, [a.symbol], 30).get(a.symbol)
                return f"Je n'ai pris aucune décision sur {a.name}." + (f" À ma dernière analyse : {an.score:.0f}/100, {an.components[0]['detail'].lower()}." if an else " Je ne l'ai pas encore analysé.")
            rows = list(s.execute(q.where(Decision.side == "buy", Decision.outcome.in_(("rejected", "skipped"))).limit(4)))
        return "Mes derniers refus d'acheter : " + " ; ".join(f"{n}, {d.reason}" for d, n in rows) + "." if rows else "Je n'ai refusé aucun achat récemment : aucun signal n'était assez solide pour être examiné."

    def learned(self) -> str:
        with session_scope() as s:
            ov = experience.overview(s)
            les = list(s.scalars(select(Lesson).order_by(Lesson.at.desc()).limit(3)))
            waiting = s.scalar(select(func.count()).select_from(Trade).where(Trade.side == "buy", Trade.managed_by == "auto")) or 0
        known = ov["signals"] + ov["trades"]
        if not known and not les:
            return f"Rien de solide encore. J'ai fait {waiting} achat{'s' if waiting > 1 else ''}, mais une leçon demande un résultat : elle vient à la vente, ou deux jours après un signal crypto."
        st = sorted((x for x in ov["strategies"] if x["n"]), key=lambda x: x["adj"])
        txt = f"J'ai {known} résultats en mémoire."
        if st:
            txt += f" Ma confiance a le plus baissé pour {st[0]['name']} ({st[0]['group_name'].lower()}), {pct(st[0]['mean'])} en moyenne." if st[0]["adj"] < 0 else ""
            txt += f" Elle a le plus monté pour {st[-1]['name']} ({st[-1]['group_name'].lower()}), {pct(st[-1]['mean'])} en moyenne." if st[-1]["adj"] > 0 else ""
        return txt + (" Dernières leçons : " + " ; ".join(x.title for x in les) + "." if les else "")

    def opinion(self, a: Asset) -> str:
        with session_scope() as s:
            an = latest_analyses(s, [a.symbol], 30).get(a.symbol)
        if an is None:
            return f"Je n'ai pas encore analysé {a.name}. Ouvrez sa fiche et touchez « Analyser maintenant », ou dites-moi de le privilégier."
        word = {"buy": "je suis à l'achat", "watch": "je surveille, sans acheter", "avoid": "je reste à l'écart"}[an.verdict]
        best = STRATEGIES[an.best_strategy].name if an.best_strategy in STRATEGIES else None
        with session_scope() as s:
            from ..data import news
            press = news.mood(s, a.symbol)
        txt = f"{a.name} : {an.score:.0f}/100, {word}. {an.components[0]['detail']}." + (f" Stratégie concernée : {best}." if best else "")
        if press["count"]:
            feel = "plutôt bonnes" if press["score"] >= 0.2 else "plutôt mauvaises" if press["score"] <= -0.2 else "partagées"
            txt += f" Actualités {feel} ({press['count']} titres en 48 h), par exemple « {press['top']['title'][:110]} » ({press['top']['source']})."
        return txt + " C'est un avis calculé, pas un conseil."


def restore(undo: dict) -> None:
    """Remet les réglages dans l'état d'avant la consigne."""
    with session_scope() as s:
        for k, cls in (("mandate", Mandate), ("auto", AutoSettings), ("risk", RiskLimits)):
            if k in undo:
                save(s, k, cls(**undo[k]))
        if "ai" in undo:
            get_portfolio(s).ai_enabled = undo["ai"]


def summary(s: Session) -> dict:
    """Consignes en cours, pour l'affichage."""
    m = load(s, "mandate")
    names = dict(s.execute(select(Asset.symbol, Asset.name).where(Asset.symbol.in_(m.prefer + m.avoid))).all())
    got = valuate(s).equity - m.goal_from if m.goal_eur else 0
    return {"goal": {"eur": m.goal_eur, "done": got, "by": m.goal_by} if m.goal_eur else None, "prefer": [{"symbol": x, "name": names.get(x, x)} for x in m.prefer],
            "avoid": [{"symbol": x, "name": names.get(x, x)} for x in m.avoid], "max_order_eur": m.max_order_eur, "reserve_eur": m.reserve_eur or None, "take_gain": m.take_gain, "markets": load(s, "auto").markets}
