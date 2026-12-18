"""Réglages modifiables depuis l'application, validés puis stockés en base."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from .models import Setting
from .tenant import current_uid


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RiskLimits(Strict):
    risk_per_trade: float = Field(0.01, ge=0.001, le=0.05)  # perte max au stop / capital
    max_position: float = Field(0.20, ge=0.02, le=0.5)
    max_exposure: float = Field(0.80, ge=0.1, le=1.0)
    max_positions: int = Field(8, ge=1, le=30)
    max_daily_loss: float = Field(0.03, ge=0.005, le=0.2)
    max_drawdown: float = Field(0.15, ge=0.03, le=0.5)
    max_correlation: float = Field(0.85, ge=0.3, le=1.0)
    max_fee_ratio: float = Field(0.01, ge=0.001, le=0.05)  # frais aller-retour / montant
    max_turnover_share: float = Field(0.01, ge=0.0001, le=0.1)  # ordre / volume quotidien
    min_turnover_eur: float = Field(200_000, ge=0, le=1e9)
    min_order_eur: float = Field(10, ge=1, le=1000)
    max_price_gap_atr: float = Field(6, ge=2, le=20)  # écart anormal depuis la dernière bougie
    repeat_cooldown_minutes: int = Field(60, ge=1, le=10080)
    max_trades_per_day: int = Field(20, ge=1, le=200)


class Fee(Strict):
    rate: float = Field(0.001, ge=0, le=0.02)
    minimum: float = Field(0, ge=0, le=20)
    slippage: float = Field(0.0005, ge=0, le=0.02)


class Fees(Strict):
    crypto: Fee = Fee(rate=0.001, minimum=0, slippage=0.0005)
    stock: Fee = Fee(rate=0.001, minimum=0, slippage=0.0005)
    etf: Fee = Fee(rate=0.001, minimum=0, slippage=0.0003)
    forex: Fee = Fee(rate=0.0002, minimum=0, slippage=0.0001)
    commodity: Fee = Fee(rate=0.0005, minimum=0, slippage=0.0004)

    def get(self, market: str) -> Fee:
        return getattr(self, market, self.stock)


class AutoSettings(Strict):
    min_score: float = Field(60, ge=40, le=95)
    markets: list[str] = ["crypto", "stock", "etf", "forex", "commodity"]
    max_new_per_cycle: int = Field(2, ge=1, le=10)


class NotifySettings(Strict):
    opportunity: bool = True
    buy: bool = True
    sell: bool = True
    stop_loss: bool = True
    take_profit: bool = True
    volatility: bool = True
    connection: bool = True
    engine: bool = True
    strategy: bool = True
    risk: bool = True


class AccessSettings(Strict):
    """Réservé au propriétaire : qui peut créer un compte avec Google."""
    open: bool = False  # sinon, seules les adresses invitées
    max_members: int = Field(20, ge=1, le=500)  # l'hébergement gratuit ne suit plus au-delà d'une vingtaine


class Tier(Strict):
    name: str = Field(min_length=1, max_length=30)
    price_eur: float = Field(ge=0.5, le=999, allow_inf_nan=False)
    messages: int = Field(ge=1, le=5000)  # messages à l'IA par jour
    backtest: bool = False
    capital: bool = False  # capital virtuel de départ au choix


class Plans(Strict):
    """Réservé au propriétaire : les formules d'abonnement."""
    essentiel: Tier = Tier(name="Essentiel", price_eur=4.99, messages=20)
    pro: Tier = Tier(name="Pro", price_eur=9.99, messages=100, backtest=True)
    elite: Tier = Tier(name="Élite", price_eur=19.99, messages=400, backtest=True, capital=True)
    trial_days: int = Field(3, ge=0, le=60)


class Legal(Strict):
    """Réservé au propriétaire : qui édite le site, affiché dans les mentions légales et les conditions."""
    name: str = Field("", max_length=120)
    status: str = Field("", max_length=120)  # par exemple « Entrepreneur individuel (micro-entreprise) »
    siret: str = Field("", max_length=20)
    address: str = Field("", max_length=200)
    email: str = Field("", max_length=120)
    mediator: str = Field("", max_length=200)  # médiateur de la consommation : nom et adresse du site


class Mandate(Strict):
    """Ce que le propriétaire du compte a demandé à son IA, en lui parlant."""
    goal_eur: float | None = Field(None, gt=0, le=1e7)
    goal_from: float = 0.0  # capital au moment de la demande
    goal_set: str = ""
    goal_by: str = ""
    prefer: list[str] = Field([], max_length=12)
    avoid: list[str] = Field([], max_length=60)
    max_order_eur: float | None = Field(None, ge=1, le=1e6)
    reserve_eur: float = Field(0, ge=0, le=1e7)
    take_gain: float | None = Field(None, ge=0.01, le=5)  # l'IA encaisse une position dès ce gain, en fraction


SECTIONS: dict[str, type[BaseModel]] = {
    "risk": RiskLimits,
    "fees": Fees,
    "auto": AutoSettings,
    "notify": NotifySettings,
    "access": AccessSettings,
    "mandate": Mandate,
    "plans": Plans,
    "legal": Legal,
}


def load(s: Session, key: str):
    row = s.get(Setting, (current_uid(), key))
    return SECTIONS[key].model_validate(row.value if row else {})


def save(s: Session, key: str, value: BaseModel) -> None:
    row = s.get(Setting, (current_uid(), key))
    if row:
        row.value = value.model_dump()
    else:
        s.add(Setting(key=key, value=value.model_dump()))
