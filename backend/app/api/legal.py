"""Conditions d'utilisation et mentions légales, lisibles sans compte."""
from __future__ import annotations

from html import escape

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from ..abonnement import plans
from ..app_settings import Legal, load, save
from ..db import get_db
from ..models import User
from ..security import audit, owner_only
from ..tenant import OWNER_ID, acting

router = APIRouter(prefix="/api", tags=["légal"])
STYLE = """<style>body{background:#080707;color:#f6f1eb;font:17px/1.6 system-ui,sans-serif;max-width:46rem;margin:0 auto;padding:2rem 1.25rem 4rem}
h1{font:500 2.2rem/1.15 Georgia,serif}h2{font-size:1.15rem;margin-top:2.2rem}a{color:#ecdcc6}.note{border:1px solid #ff8271;border-radius:16px;padding:1rem 1.2rem}
.vide{color:#ff8271}</style>"""


def legal(s: Session) -> Legal:
    with acting(OWNER_ID):
        return load(s, "legal")


def v(x: str, what: str) -> str:
    return escape(x) if x else f'<span class="vide">[{what} à renseigner dans Administration]</span>'


def page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(f'<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · NEXTRADE AI</title>{STYLE}'
                        f'<body><p><a href="/">← NEXTRADE AI</a></p><h1>{title}</h1>{body}</body></html>', headers={"Cache-Control": "no-store"})


@router.get("/legal/mentions", include_in_schema=False)
def mentions(s: Session = Depends(get_db)):
    e = legal(s)
    return page("Mentions légales", f"""
<h2>Éditeur</h2><p>{v(e.name, "Nom")}<br>{v(e.status, "Statut")}<br>SIRET : {v(e.siret, "Numéro SIRET")}<br>{v(e.address, "Adresse")}<br>Contact : {v(e.email, "Adresse e-mail")}</p>
<p>Directeur de la publication : {v(e.name, "Nom")}.</p>
<h2>Hébergement</h2><p>Application : Render Services, Inc., États-Unis (render.com).<br>Base de données : Supabase, Inc., serveurs dans l'Union européenne (supabase.com).</p>
<h2>Données personnelles</h2><p>Voir la <a href="/confidentialite.html">politique de confidentialité</a>.</p>
<p><a href="/api/legal/cgu">Conditions générales d'utilisation et de vente</a></p>""")


@router.get("/legal/cgu", include_in_schema=False)
def cgu(s: Session = Depends(get_db)):
    e, p = legal(s), plans(s)
    prices = "".join(f"<li>{escape(t.name)} : {t.price_eur:.2f} € TTC par mois</li>".replace(".", ",") for t in (p.essentiel, p.pro, p.elite))
    return page("Conditions générales", f"""
<p class="note"><strong>NEXTRADE AI est un simulateur.</strong> L'IA y investit de l'argent virtuel. Le service ne donne aucun conseil en investissement personnalisé, ne transmet aucun ordre
en argent réel pour ses abonnés et ne détient jamais leurs fonds. Ses analyses sont produites automatiquement, les mêmes pour tous, et peuvent être fausses.
Les résultats passés, virtuels ou réels, ne garantissent pas les résultats futurs.</p>
<h2>1. Objet</h2><p>Les présentes conditions régissent l'utilisation du site NEXTRADE AI, édité par {v(e.name, "Nom")} (voir les <a href="/api/legal/mentions">mentions légales</a>),
et la vente d'abonnements donnant accès à ses fonctions.</p>
<h2>2. Le service</h2><p>Le service comprend : un portefeuille d'argent virtuel géré par une IA, des analyses automatiques de marchés, une discussion avec l'IA pour régler son comportement
sur le portefeuille virtuel, et la possibilité de reproduire les décisions de l'IA sur un <strong>compte de démonstration</strong> (argent fictif) ouvert par l'utilisateur chez un courtier.
Toute décision d'investir de l'argent réel est prise par l'utilisateur seul, chez le prestataire de son choix, sous sa propre responsabilité.</p>
<h2>3. Compte</h2><p>Le service est réservé aux personnes majeures. L'utilisateur garde ses accès confidentiels. Les clés d'un compte de démonstration sont chiffrées et peuvent être retirées à tout moment.</p>
<h2>4. Abonnements et prix</h2><ul>{prices}</ul><p>Chaque nouveau compte peut bénéficier une fois d'un essai gratuit de {p.trial_days} jours, sans moyen de paiement.
L'abonnement est payé chaque mois d'avance par carte, via Stripe, et se renouvelle automatiquement. Le site ne voit jamais les données de carte.</p>
<h2>5. Résiliation</h2><p>L'utilisateur peut résilier à tout moment depuis la page Abonnement. L'accès dure jusqu'à la fin de la période payée ; aucun mois commencé n'est remboursé.
Sans abonnement actif, le compte reste consultable en lecture seule. L'éditeur peut suspendre un compte en cas d'usage abusif.</p>
<h2>6. Droit de rétractation</h2><p>Le consommateur dispose en principe de 14 jours pour se rétracter. Le service étant fourni immédiatement après le paiement,
l'utilisateur demande expressément, au moment de s'abonner, son exécution immédiate et reconnaît perdre son droit de rétractation dès cette exécution (article L221-28 du Code de la consommation).</p>
<h2>7. Disponibilité</h2><p>Le service est fourni tel quel. Il peut être interrompu (maintenance, panne d'un hébergeur ou d'une source de données). Les prix affichés peuvent être différés.
Aucune disponibilité permanente n'est garantie.</p>
<h2>8. Responsabilité</h2><p>Les analyses, scores, avis et décisions de l'IA sont des informations générales et automatiques, pas des recommandations personnalisées.
L'éditeur n'est pas responsable des décisions d'investissement que l'utilisateur prend ailleurs avec son argent réel, ni des ordres exécutés par un courtier tiers.</p>
<h2>9. Données personnelles</h2><p>Voir la <a href="/confidentialite.html">politique de confidentialité</a>.</p>
<h2>10. Médiation et droit applicable</h2><p>En cas de litige, le consommateur peut recourir gratuitement au médiateur de la consommation : {v(e.mediator, "Médiateur de la consommation")}.
Les présentes conditions sont soumises au droit français.</p>""")


@router.get("/admin/legal")
def get_legal(s: Session = Depends(get_db), u: User = Depends(owner_only)):
    return legal(s)


@router.put("/admin/legal")
def set_legal(body: Legal, s: Session = Depends(get_db), u: User = Depends(owner_only)):
    with acting(OWNER_ID):
        save(s, "legal", body)
    audit(s, u.email, "legal.editeur", {})
    return body

