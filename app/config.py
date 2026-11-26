from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    """Settings needed by Alembic, without application secrets."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str


class Settings(DatabaseSettings):
    session_secret: str = Field(min_length=32)
    session_cookie_secure: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
