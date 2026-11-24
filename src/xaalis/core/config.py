from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://xaalis:xaalis@localhost:5432/xaalis"
    redis_url: str = "redis://localhost:6379/0"  # vide = limiteur en memoire (tests)
    key_pepper: str = "dev-only-pepper-change-me"
    jwt_secret: str = "dev-only-jwt-secret-change-me-0123456789"
    operators_url: str = "http://localhost:8100"
    operators_callback_base: str = "http://localhost:8000"
    operator_secret: str = "dev-only-operator-secret-0123456789"
    log_level: str = "INFO"

    intent_ttl_seconds: int = 900  # XG-07 : 15 minutes
    rate_limit_key_per_minute: int = 100  # XG-13
    rate_limit_payer_per_minute: int = 20  # XG-13
    max_body_bytes: int = 65_536  # API4
    sse_poll_ms: int = 300
    worker_interval_ms: int = 1000
    webhook_timeout_seconds: int = 5
    signature_tolerance_seconds: int = 300

    # Donnees de demonstration (environnement TEST uniquement, sans valeur reelle).
    demo_secret_key: str = "sk_test_de000001_demoKeyNotASecret"
    demo_publishable_key: str = "pk_test_demoPublishableKey"
    demo_webhook_secret: str = "whsec_demoNotASecret"
    demo_webhook_url: str = "http://merchant-demo:8200/webhooks"


@lru_cache
def get_settings() -> Settings:
    return Settings()
