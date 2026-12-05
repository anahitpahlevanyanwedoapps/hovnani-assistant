from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# RERANK_MODEL_ARN when empty (Cohere Rerank 3.5 in AWS_REGION)
DEFAULT_RERANK_MODEL_ARN = "arn:aws:bedrock:{region}::foundation-model/cohere.rerank-v3-5:0"


class Settings(BaseSettings):
    """Read from environment variables (and backend/.env when present)."""

    # hide_input_in_errors: a config error must never print SECRET_KEY or other values into logs
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True
    )

    # Signs nothing user-visible yet, but required so a real key is always set. Generate with:
    #   python -c "import secrets; print(secrets.token_urlsafe(48))"
    secret_key: str = Field(min_length=32)
    # "production" refuses to start with any fake/none AI provider or ALLOW_GENERAL_ANSWERS=true
    environment: Literal["development", "production"] = "development"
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

    # --- Guardrails (app/ai/nodes/guardrails.py, app/ai/nodes/emergency.py) ---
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

    # --- Router (app/ai/nodes/route.py) ---
    # "fake" = keyword matching; "llm" = small Bedrock model with structured output
    router_provider: Literal["fake", "llm"] = "fake"
    # optional; falls back to BEDROCK_MODEL_ID
    router_model_id: str = ""
    # below this the question counts as "no fitting collection" (not_covered)
    router_min_confidence: float = Field(default=0.4, ge=0, le=1)

    # --- Knowledge Base (app/knowledge/kb.py) — read-only ---
    # "fake" = canned passages; "bedrock" = Amazon Bedrock Knowledge Base (Retrieve API)
    knowledge_provider: Literal["fake", "bedrock"] = "fake"
    bedrock_kb_id: str = ""
    retrieve_top_k: int = Field(default=5, ge=1, le=100)
    # results scoring below this are dropped (0..1)
    retrieve_min_score: float = Field(default=0.3, ge=0, le=1)
    # the Bedrock Retrieve query has a length limit: longer questions are searched with their END only
    # (cut at a word boundary); the answer model still gets the full question
    retrieve_max_query_chars: int = Field(default=1000, ge=100, le=20000)
    # false = no passages found -> "not covered by my sources" (the default, required in production);
    # true  = a short general answer that says no sources were found (DEVELOPMENT ONLY)
    allow_general_answers: bool = False

    # --- Reranking (app/knowledge/rerank.py) ---
    # "none" = vector order only (default, exactly the old behavior); "fake" = word overlap (tests / dev);
    # "bedrock" = Amazon Bedrock Rerank API (Cohere Rerank; an AWS Marketplace model);
    # "llm" = a Bedrock chat model scores every candidate (prompts/rerank.md, structured output)
    rerank_provider: Literal["none", "fake", "bedrock", "llm"] = "none"
    # "bedrock" only; empty = arn:aws:bedrock:<AWS_REGION>::foundation-model/cohere.rerank-v3-5:0
    rerank_model_arn: str = ""
    # "llm" only; optional, falls back to ROUTER_MODEL_ID, then BEDROCK_MODEL_ID
    rerank_model_id: str = ""
    # with reranking on, the Knowledge Base is asked for this many candidates (no RETRIEVE_MIN_SCORE filter)
    retrieve_candidates: int = Field(default=20, ge=1, le=100)
    # passages kept after reranking (sent to the answer model)
    rerank_top_n: int = Field(default=5, ge=1, le=100)
    # reranked passages scoring below this are dropped (0..1)
    rerank_min_score: float = Field(default=0.1, ge=0, le=1)
    # the whole Rerank call; on timeout the vector order is used
    rerank_timeout_seconds: float = Field(default=6, gt=0)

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
        if self.router_provider == "llm":
            if not (self.router_model_id or self.bedrock_model_id):
                raise ValueError("ROUTER_PROVIDER=llm needs ROUTER_MODEL_ID or BEDROCK_MODEL_ID")
            if not self.aws_region:
                raise ValueError("ROUTER_PROVIDER=llm needs AWS_REGION")
        if self.knowledge_provider == "bedrock":
            if not self.bedrock_kb_id:
                raise ValueError("KNOWLEDGE_PROVIDER=bedrock needs BEDROCK_KB_ID")
            if not self.aws_region:
                raise ValueError("KNOWLEDGE_PROVIDER=bedrock needs AWS_REGION")
        if self.rerank_provider in ("bedrock", "llm") and not self.aws_region:
            raise ValueError(f"RERANK_PROVIDER={self.rerank_provider} needs AWS_REGION")
        if self.rerank_provider == "llm" and not (
            self.rerank_model_id or self.router_model_id or self.bedrock_model_id
        ):
            raise ValueError("RERANK_PROVIDER=llm needs RERANK_MODEL_ID, ROUTER_MODEL_ID or BEDROCK_MODEL_ID")
        if not self.rerank_model_arn and self.aws_region:
            self.rerank_model_arn = DEFAULT_RERANK_MODEL_ARN.format(region=self.aws_region)
        if self.environment == "production":
            problems = [
                f"{name}={value}"
                for name, value, fake in (
                    ("LLM_PROVIDER", self.llm_provider, "fake"),
                    ("EMERGENCY_PROVIDER", self.emergency_provider, "fake"),
                    ("GUARDRAIL_PROVIDER", self.guardrail_provider, "none"),
                    ("ROUTER_PROVIDER", self.router_provider, "fake"),
                    ("KNOWLEDGE_PROVIDER", self.knowledge_provider, "fake"),
                    ("RERANK_PROVIDER", self.rerank_provider, "fake"),  # "none" is allowed
                )
                if value == fake
            ]
            if self.allow_general_answers:
                problems.append("ALLOW_GENERAL_ANSWERS=true")
            if problems:
                raise ValueError(
                    "ENVIRONMENT=production refuses to start with development settings: "
                    + ", ".join(problems)
                )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
