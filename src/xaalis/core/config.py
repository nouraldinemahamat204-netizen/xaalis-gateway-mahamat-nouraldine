from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://xaalis:xaalis@localhost:5432/xaalis"
    redis_url: str = "redis://localhost:6379/0"
    key_pepper: str = "dev-only-pepper-change-me"
    jwt_secret: str = "dev-only-jwt-secret-change-me-0123456789"
    operators_url: str = "http://localhost:8100"
    operators_callback_base: str = "http://localhost:8000"
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
