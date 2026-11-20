from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from environment variables (and backend/.env when present)."""

    # hide_input_in_errors: a config error must never print SECRET_KEY or other values into logs
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True
    )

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
    # Used by every AWS call (model, guardrail, emergency check). Credentials: default AWS chain only.
    aws_region: str = ""

    # --- Guardrails (app/ai/bedrock_guardrail.py, app/ai/emergency.py) ---
    # "none" = no guardrail call (dev without AWS); "bedrock" = Amazon Bedrock ApplyGuardrail
    guardrail_provider: Literal["none", "bedrock"] = "none"
    bedrock_guardrail_id: str = ""
    # a published, numbered version ("1", "2", …); DRAFT changes whenever someone edits it: not allowed
    bedrock_guardrail_version: str = ""
    # "fake" = keyword list (development only); "llm" = small Bedrock model with structured output
    emergency_provider: Literal["fake", "llm"] = "fake"
    # optional; falls back to BEDROCK_MODEL_ID
    emergency_model_id: str = ""
    # per call, for both the guardrail and the emergency check
    guardrail_timeout_seconds: float = Field(default=5, gt=0)

    @model_validator(mode="after")
    def _check_aws_settings(self) -> "Settings":
        """Fail at startup with a clear message instead of on the first chat message."""
        if self.guardrail_provider == "bedrock":
            if not self.bedrock_guardrail_id:
                raise ValueError("GUARDRAIL_PROVIDER=bedrock needs BEDROCK_GUARDRAIL_ID")
            if not self.bedrock_guardrail_version.isdigit():
                raise ValueError(
                    "GUARDRAIL_PROVIDER=bedrock needs BEDROCK_GUARDRAIL_VERSION set to a published version "
                    f"number like 1 (got {self.bedrock_guardrail_version!r}; DRAFT is not allowed)"
                )
            if not self.aws_region:
                raise ValueError("GUARDRAIL_PROVIDER=bedrock needs AWS_REGION")
        if self.emergency_provider == "llm":
            if not (self.emergency_model_id or self.bedrock_model_id):
                raise ValueError("EMERGENCY_PROVIDER=llm needs EMERGENCY_MODEL_ID or BEDROCK_MODEL_ID")
            if not self.aws_region:
                raise ValueError("EMERGENCY_PROVIDER=llm needs AWS_REGION")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
