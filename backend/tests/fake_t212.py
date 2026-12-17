"""Faux Trading 212, pour les tests et la vérification de l'interface. Comme le vrai, il exécute deux fois un ordre envoyé deux fois."""
import json

import httpx

from app.db import utcnow

INSTR = [{"ticker": t, "shortName": n, "name": n, "currencyCode": c, "type": k, "maxOpenQuantity": 1e4} for t, n, c, k in (
    ("AAPL_US_EQ", "AAPL", "USD", "STOCK"), ("MCp_EQ", "MC", "EUR", "STOCK"), ("MC_US_EQ", "MC", "USD", "STOCK"), ("SPY_US_EQ", "SPY", "USD", "ETF"), ("TSLA_US_EQ", "TSLA", "USD", "STOCK"), ("BTC_EQ", "BTC", "USD", "CRYPTO"))]


class Fake:
    """Serveur simulé. `lose` : l'ordre passe mais la réponse se perd."""

    def __init__(self):
        self.cash, self.pos, self.orders, self.lose, self.fail, self.currency, self.posts, self.drop = 5000.0, {}, [], False, None, "EUR", 0, 0.0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        p = req.url.path.removeprefix("/api/v0")
        if self.fail:
            return httpx.Response(self.fail, json={})
        if p == "/equity/account/summary":
            inv = sum(q * 100 for q in self.pos.values())
            return httpx.Response(200, json={"currency": self.currency, "id": 1, "totalValue": self.cash + inv - self.drop, "cash": {"availableToTrade": self.cash, "inPies": 0, "reservedForOrders": 0},
                                             "investments": {"currentValue": inv, "realizedProfitLoss": 0, "totalCost": inv, "unrealizedProfitLoss": 0}})
        if p == "/equity/positions":
            return httpx.Response(200, json=[{"instrument": {"ticker": t, "name": t, "currency": "USD", "isin": ""}, "quantity": q, "quantityAvailableForTrading": q, "currentPrice": 1, "averagePricePaid": 1,
                                              "walletImpact": {"currentValue": q * 100, "unrealizedProfitLoss": 0, "totalCost": q * 100}} for t, q in self.pos.items() if q])
        if p == "/equity/metadata/instruments":
            return httpx.Response(200, json=INSTR)
        if p == "/equity/history/orders":
            return httpx.Response(200, json={"items": [{"order": o, "fill": {"quantity": o["quantity"], "walletImpact": {"netValue": abs(o["quantity"]) * 100}}} for o in self.orders], "nextPagePath": None})
        if p == "/equity/orders/market":
            self.posts += 1
            d = json.loads(req.content)
            o = {"id": 100 + len(self.orders), "ticker": d["ticker"], "quantity": d["quantity"], "filledQuantity": d["quantity"], "status": "FILLED", "initiatedFrom": "API",
                 "createdAt": utcnow().isoformat().replace("+00:00", "Z")}
            self.orders.append(o)
            self.pos[d["ticker"]] = self.pos.get(d["ticker"], 0) + d["quantity"]
            if self.lose:
                raise httpx.ReadTimeout("perdu")
            return httpx.Response(200, json=o | {"status": "NEW", "filledQuantity": 0})
        return httpx.Response(404, json={})
