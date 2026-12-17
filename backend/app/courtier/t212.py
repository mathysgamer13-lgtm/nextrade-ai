"""Client de l'API publique de Trading 212 (bêta). Référence : https://docs.trading212.com/api.md

Règle essentielle : leur API exécute deux fois un ordre envoyé deux fois. Ce client ne réessaie donc JAMAIS un envoi, et distingue
« certainement pas reçu » de « peut-être reçu ».
"""
from __future__ import annotations

import httpx

BASE = {"demo": "https://demo.trading212.com/api/v0", "live": "https://live.trading212.com/api/v0"}


class CourtierError(Exception):
    """L'ordre n'a pas été accepté, de façon certaine."""


class Incertain(CourtierError):
    """La réponse s'est perdue : l'ordre est peut-être passé. Il ne faut surtout pas le renvoyer."""


class T212:
    def __init__(self, mode: str, key: str, secret: str, client: httpx.Client | None = None):
        self.http = client or httpx.Client(base_url=BASE[mode], auth=(key, secret), timeout=20)

    def _get(self, path: str, **params):
        try:
            r = self.http.get(path, params=params or None)
        except httpx.HTTPError as e:
            raise CourtierError(f"Courtier injoignable ({type(e).__name__})") from e
        return self._read(r)

    @staticmethod
    def _read(r: httpx.Response):
        if r.status_code == 200:
            return r.json()
        raise CourtierError({401: "Clés refusées par le courtier", 403: "Il manque un droit à ces clés", 429: "Trop de demandes au courtier, réessayez dans une minute",
                             404: "Introuvable chez le courtier"}.get(r.status_code, f"Le courtier a répondu une erreur {r.status_code}"))

    def summary(self) -> dict:
        return self._get("/equity/account/summary")

    def positions(self) -> list[dict]:
        return self._get("/equity/positions")

    def instruments(self) -> list[dict]:
        return self._get("/equity/metadata/instruments")

    def order(self, oid: str) -> dict:
        return self._get(f"/equity/orders/{oid}")

    def history(self, ticker: str | None = None, limit: int = 50) -> list[dict]:
        return self._get("/equity/history/orders", limit=limit, **({"ticker": ticker} if ticker else {})).get("items", [])

    def market(self, ticker: str, quantity: float) -> dict:
        """Ordre au marché. Quantité négative pour vendre."""
        try:
            r = self.http.post("/equity/orders/market", json={"ticker": ticker, "quantity": quantity, "extendedHours": False})
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as e:
            raise CourtierError("Courtier injoignable : ordre non envoyé") from e
        except httpx.HTTPError as e:
            raise Incertain(f"Réponse perdue ({type(e).__name__})") from e
        if r.status_code == 408 or r.status_code >= 500:
            raise Incertain(f"Le courtier a répondu une erreur {r.status_code}")
        if r.status_code == 400:
            try:
                d = r.json()
                why = str(d.get("clarification") or d.get("detail") or d.get("code") or "")[:160]
            except ValueError:
                why = ""
            raise CourtierError("Ordre refusé par le courtier" + (f" : {why}" if why else ""))
        try:
            return self._read(r)
        except ValueError as e:
            raise Incertain("Réponse illisible") from e
