from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from environment variables (and backend/.env when present)."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Signs nothing user-visible yet, but required so a real key is always set. Generate with:
    #   python -c "import secrets; print(secrets.token_urlsafe(48))"
    secret_key: str = Field(min_length=32)
    # true behind HTTPS (production); false for http://localhost
    cookie_secure: bool = False
    database_url: str = "sqlite+aiosqlite:///./data/assistant.db"

    # --- AI (app/ai) ---
    # "fake" = canned streaming answer, no network or AWS needed; "bedrock" = AWS Bedrock (Converse API)
    llm_provider: Literal["fake", "bedrock"] = "fake"
    # Used as-is: a model id or a cross-region inference profile id (e.g. "eu.…" / "us.…")
    bedrock_model_id: str = ""
    aws_region: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
