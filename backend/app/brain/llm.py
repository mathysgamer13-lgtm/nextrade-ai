"""Traduction d'un message libre en consignes, par un modèle de langage (Groq par défaut, compatible OpenAI).

Le modèle ne fait que traduire : il rend une liste d'actions d'un vocabulaire fermé, que le code vérifie puis exécute
avec les mêmes garde-fous que tout le reste. Il ne passe aucun ordre, ne voit aucun secret et n'écrit aucune réponse
affichée telle quelle. S'il est absent, lent ou en panne, la compréhension par règles prend le relais.
"""
from __future__ import annotations

import json
import logging

import httpx

from ..config import get_settings

log = logging.getLogger("nextrade.llm")
KINDS = {"goal", "take_gain", "prefer", "avoid", "markets", "max_order", "reserve", "risk", "ai", "buy", "sell", "forget", "ask", "unsupported"}

PROMPT = """Tu traduis les messages qu'un utilisateur français écrit à l'IA de trading de son portefeuille VIRTUEL en une liste d'actions JSON.
Réponds uniquement par un objet {"actions": [...]}, dans l'ordre du message. Une phrase peut contenir plusieurs actions. Fautes d'orthographe et langage familier sont normaux.

Actions permises (n'invente aucun autre type ni champ) :
- {"type":"goal","gain_eur":N} ou {"type":"goal","gain_pct":N} ou {"type":"goal","target_value_eur":N} ; ajoute "days":N si une durée est dite. target_value_eur = valeur totale du portefeuille à atteindre (« arrête-toi à 10000 € », « quand le portefeuille vaudra 2000 € »). « double mon argent » = gain_pct 100.
- {"type":"take_gain","pct":N} : vendre d'elle-même chaque position quand elle gagne N % (« prends tes bénéfices », « vends quand tu as un bon bénéfice »). Sans chiffre donné, pct = null.
- {"type":"prefer","assets":["nom"...]} ou {"type":"prefer","theme":"..."} : investir de préférence dans ces actifs ou ce thème (tech, luxe, entreprises françaises, IA, énergie, santé, métaux...). Ajoute "everything":true si l'utilisateur veut tout y mettre.
- {"type":"avoid","assets":[...]} ou {"type":"avoid","theme":"..."} : ne plus acheter ces actifs.
- {"type":"markets","market":"crypto|stock|etf|forex|commodity","how":"only|no|yes"} : marché entier (« n'achète que des actions », « évite les cryptos », « tu peux acheter des ETF »).
- {"type":"max_order","eur":N} : montant maximal par achat. {"type":"reserve","eur":N} : somme à toujours garder de côté.
- {"type":"risk","level":"prudent|équilibré|dynamique"}.
- {"type":"ai","on":true|false} : reprendre ou suspendre toute l'activité de l'IA.
- {"type":"buy","asset":"nom","eur":N} : acheter maintenant un montant en euros. Sans montant en euros, utilise prefer.
- {"type":"sell","asset":"nom ou all","fraction":0.25|0.5|1}.
- {"type":"forget","what":"goal|reserve|max_order|take_gain|all|asset","asset":"nom"} take_gain = la vente automatique à un pourcentage de bénéfice (« oublie l'encaissement », « arrête de vendre à 10 % ») ; goal = l'objectif de gain ou de valeur. Ne confonds pas les deux.
- {"type":"ask","topic":"status|learned|doing|recap|why|opinion|help","asset":"nom ou null"} : question (« combien j'ai gagné », « qu'as-tu appris », « tu fais quoi », « mes consignes », « pourquoi tu as acheté X », « que penses-tu de X »).
- {"type":"unsupported"} : tout le reste (prédire l'avenir, ordre conditionnel sur un seul actif, sujet sans rapport, argent réel).
Les noms d'actifs restent tels que l'utilisateur les écrit (« apple », « le bitcoin », « l'or », « lvmh »). N'ajoute jamais d'action que l'utilisateur n'a pas demandée."""


def enabled() -> bool:
    return bool(get_settings().llm_api_key)


def translate(text: str, context: str) -> list[dict]:
    """Lève une exception si le modèle est indisponible ou répond mal : l'appelant revient alors aux règles."""
    cfg = get_settings()
    r = httpx.post(cfg.llm_base_url.rstrip("/") + "/chat/completions", timeout=12, headers={"Authorization": f"Bearer {cfg.llm_api_key}"}, json={
        "model": cfg.llm_model, "temperature": 0, "max_tokens": 700, "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": PROMPT + "\n\nContexte : " + context}, {"role": "user", "content": text}]})
    r.raise_for_status()
    acts = json.loads(r.json()["choices"][0]["message"]["content"])["actions"]
    if not isinstance(acts, list) or not acts or not all(isinstance(a, dict) and a.get("type") in KINDS for a in acts):
        raise ValueError("réponse hors vocabulaire")
    return acts[:8]


def rate_news(name: str, titles: list[str]) -> list[float]:
    """Note chaque titre de -1 (très mauvais pour le cours) à +1 (très bon). Lève une exception en cas de doute."""
    cfg = get_settings()
    numbered = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(titles))
    r = httpx.post(cfg.llm_base_url.rstrip("/") + "/chat/completions", timeout=15, headers={"Authorization": f"Bearer {cfg.llm_api_key}"}, json={
        "model": cfg.llm_model, "temperature": 0, "max_tokens": 300, "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": f"Pour chaque titre d'actualité, estime son effet probable sur le cours de « {name} » : nombre de -1 (très défavorable) à 1 (très favorable), "
                      "0 si le titre ne concerne pas vraiment cet actif ou est neutre. Réponds uniquement {\"scores\": [...]}, un nombre par titre, dans l'ordre."},
                     {"role": "user", "content": numbered}]})
    r.raise_for_status()
    xs = json.loads(r.json()["choices"][0]["message"]["content"])["scores"]
    if len(xs) != len(titles):
        raise ValueError("nombre de notes inattendu")
    return [max(-1.0, min(1.0, float(x))) for x in xs]
