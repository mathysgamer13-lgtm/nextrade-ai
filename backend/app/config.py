"""Configuration lue depuis l'environnement. Aucun secret n'a de valeur par défaut utilisable en production."""
from __future__ import annotations

from functools import lru_cache

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"  # development | test | production (serveur web) | worker (GitHub Actions)
    database_url: str = "sqlite:///./nextrade.db"
    # Facultatif : mot de passe fourni à part, sans devoir l'encoder dans l'adresse.
    database_password: str = ""

    # Sert à signer les modèles d'IA stockés en base. 32 caractères minimum en production.
    secret_key: str = "dev-only-secret-change-me"
    # Exigé pour créer le compte propriétaire : empêche un inconnu de s'approprier l'instance.
    setup_token: str = "dev-setup"
    # Jeton du réveil externe (Cloudflare Worker, cron-job.org, GitHub Actions).
    engine_token: str = "dev-engine"
    # Clé Fernet qui chiffre les sauvegardes.
    backup_key: str = ""

    # Connexion avec Google (facultative). Sans ces deux valeurs, le bouton n'apparaît pas.
    google_client_id: str = ""
    google_client_secret: str = ""
    public_url: str = ""  # adresse publique du site ; Render la fournit seul
    render_external_url: str = ""

    session_days: int = 30
    allowed_origins: str = ""  # origines supplémentaires, séparées par des virgules

    # Moteur
    engine_embedded: bool = True  # boucle interne au serveur web
    engine_interval_seconds: int = 120
    engine_lease_seconds: int = 240
    engine_stale_seconds: int = 1200  # au-delà, le moteur est considéré comme arrêté
    engine_runner: str = "web"
    scan_budget: int = 40  # actifs analysés au maximum par cycle (environ 0,7 s chacun sur le serveur gratuit)
    learning_embedded: bool = False  # l'apprentissage lourd se fait sur GitHub Actions
    enable_xgboost: bool = False

    # Notifications push (VAPID)
    vapid_public_key: str = ""
    vapid_private_key: str = ""
    vapid_subject: str = "mailto:admin@example.com"

    # Fournisseurs de données publiques
    binance_rest: str = "https://data-api.binance.vision"
    binance_ws: str = "wss://data-stream.binance.vision"
    kraken_rest: str = "https://api.kraken.com"
    frankfurter_rest: str = "https://api.frankfurter.dev/v1"

    # Compréhension des messages par un modèle de langage (facultatif). Compatible OpenAI ; Groq par défaut, offre gratuite.
    llm_api_key: str = ""
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_model: str = "openai/gpt-oss-120b"

    # Paiements (facultatif). Sans ces deux valeurs, seuls l'essai et les mois offerts donnent accès.
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""

    static_dir: str = "../frontend/dist"

    @field_validator("database_url")
    @classmethod
    def _driver(cls, v: str) -> str:
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix):]
        return v

    @model_validator(mode="after")
    def _inject_password(self) -> "Settings":
        if self.database_password and not self.database_url.startswith("sqlite"):
            from sqlalchemy.engine import make_url
            self.database_url = make_url(self.database_url).set(password=self.database_password.strip()).render_as_string(hide_password=False)
        return self

    @model_validator(mode="after")
    def _production_secrets(self) -> "Settings":
        needed = {"production": ("secret_key", "setup_token", "engine_token"), "worker": ("secret_key",)}.get(self.environment)
        if needed:
            weak = [
                name
                for name in needed
                if getattr(self, name).startswith("dev-") or len(getattr(self, name)) < 24
            ]
            if weak:
                raise ValueError(
                    "Secrets absents ou trop courts (24 caractères minimum) : " + ", ".join(w.upper() for w in weak)
                )
        return self

    @property
    def google_enabled(self) -> bool:
        return bool(self.google_client_id.strip() and self.google_client_secret.strip())

    @property
    def site_url(self) -> str:
        return (self.public_url or self.render_external_url or "http://localhost:8000").strip().rstrip("/")

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()
