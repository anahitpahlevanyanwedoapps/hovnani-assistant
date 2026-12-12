from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# RERANK_MODEL_ARN when empty (Cohere Rerank 3.5 in AWS_REGION)
DEFAULT_RERANK_MODEL_ARN = "arn:aws:bedrock:{region}::foundation-model/cohere.rerank-v3-5:0"
# the first admin's password protects every conversation's review data: longer than a normal user's (8)
ADMIN_PASSWORD_MIN_LENGTH = 12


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

    # --- First admin (app/auth/bootstrap.py) ---
    # When ADMIN_EMAIL is set, startup makes sure this account exists and is an admin (superuser): created
    # with ADMIN_PASSWORD if missing, or made admin if it exists. An existing password is NEVER changed, so
    # changing ADMIN_PASSWORD later has no effect on an account that already exists. Empty = do nothing.
    admin_email: str = ""
    admin_password: SecretStr = SecretStr("")
    admin_name: str = Field(default="Admin", min_length=1, max_length=80)

    # --- Observability (app/observability, docs/observability.md) ---
    # "text" = readable lines (development); "json" = one JSON object per line (production, CloudWatch)
    log_format: Literal["text", "json"] = "text"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # Estimated cost: USD per 1M tokens as [input, output], keyed by a part of the model id (the longest key
    # contained in the id wins, so "claude-haiku-4-5" matches "us.anthropic.claude-haiku-4-5-20251001-v1:0").
    # Defaults are Anthropic list prices; check the Bedrock price page for your region and set them as JSON:
    #   LLM_PRICES={"claude-haiku-4-5": [1.0, 5.0]}
    # A model with no price gets cost "unknown" (tokens are still recorded).
    llm_prices: dict[str, tuple[float, float]] = {"claude-haiku-4-5": (1.0, 5.0)}
    # traces older than this are deleted (checked when a new trace is saved)
    trace_retention_days: int = Field(default=30, ge=1, le=3650)

    # --- AI (app/chat/ai) ---
    # "fake" = canned streaming answer, no network or AWS needed; "bedrock" = AWS Bedrock (Converse API)
    llm_provider: Literal["fake", "bedrock"] = "fake"
    # Used as-is: a model id or a cross-region inference profile id (e.g. "eu.…" / "us.…")
    bedrock_model_id: str = ""
    # Room kept for one reply of the chat model (answer, converse, clarify). The longest real answer so far
    # was ~880 tokens (Armenian takes ~0.67 tokens per character), so 2000 never cuts a normal answer but
    # stops a runaway one. A reply that hits it is flagged "answer_truncated".
    llm_max_tokens: int = Field(default=2000, ge=256, le=8192)
    # Input budget of one answer call (estimated tokens, app/chat/ai/budget.py), NOT counting the reply room
    # above: system prompt + source passages + question come first, conversation history gets what is left
    # (newest messages first). 12000 keeps the 5 passages (~6000 for long Armenian chunks), a 2000-character
    # question (~1600) and still ~4000 tokens of history in the worst case.
    llm_context_budget: int = Field(default=12000, ge=2000, le=150000)
    # Used by every AWS call (model, guardrail, emergency check). Credentials: default AWS chain only.
    aws_region: str = ""

    # --- Guardrails (app/chat/ai/nodes/guardrails.py, app/chat/ai/nodes/emergency.py) ---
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

    # --- Router (app/chat/ai/nodes/route.py) ---
    # "fake" = keyword matching; "llm" = small Bedrock model with structured output
    router_provider: Literal["fake", "llm"] = "fake"
    # optional; falls back to BEDROCK_MODEL_ID
    router_model_id: str = ""
    # below this the question counts as "no fitting collection" (not_covered)
    router_min_confidence: float = Field(default=0.4, ge=0, le=1)

    # --- Knowledge Base (app/chat/ai/knowledge/kb.py) — read-only ---
    # "fake" = canned passages; "bedrock" = Amazon Bedrock Knowledge Base (Retrieve API)
    knowledge_provider: Literal["fake", "bedrock"] = "fake"
    bedrock_kb_id: str = ""
    retrieve_top_k: int = Field(default=5, ge=1, le=100)
    # results scoring below this are dropped (0..1)
    retrieve_min_score: float = Field(default=0.3, ge=0, le=1)
    # the Bedrock Retrieve query has a length limit: longer questions are searched with their END only
    # (cut at a word boundary); the answer model still gets the full question
    retrieve_max_query_chars: int = Field(default=1000, ge=100, le=20000)
    # true = when the child's age group is known, search only chunks labelled with that group or "all"
    # (metadata `age_group`, written by our ingestion pipeline). Keep false while the Knowledge Base still
    # holds documents without that label: they would never be found. Nothing found -> searched again
    # without the filter.
    retrieve_age_filter: bool = False
    # false = no passages found -> "not covered by my sources" (the default, required in production);
    # true  = a short general answer that says no sources were found (DEVELOPMENT ONLY)
    allow_general_answers: bool = False

    # --- Reranking (app/chat/ai/knowledge/rerank.py) ---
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

    # --- Ingestion API (app/ingestion, docs/ingestion.md) ---
    # local storage: <dir>/<document_id>/original.<ext>, relative to the backend dir (Docker: /app/data/...)
    ingest_storage_dir: Path = Path("data/ingest")
    # POST /api/ingest/documents/text: longest `content` accepted (characters, as sent) -> else 413
    ingest_max_text_chars: int = Field(default=200_000, ge=1)
    # POST /api/ingest/documents/file: largest file accepted (MB) -> else 413
    ingest_max_file_mb: int = Field(default=20, ge=1, le=500)

    # --- Ingestion pipeline (app/ingestion/pipeline): received documents -> chunks -> Knowledge Base ---
    # true = the backend runs the worker in the background (one uvicorn worker only); false = run it by hand:
    #   uv run python -m app.ingestion.pipeline.worker --once
    ingest_worker_enabled: bool = False
    ingest_worker_interval_seconds: float = Field(default=10, gt=0)
    # chunk size in characters (body only; the context header comes on top). Cohere Embed Multilingual v3
    # reads at most 512 tokens per chunk; Armenian needs more tokens per word than English. Tune with eval.
    ingest_chunk_max_chars: int = Field(default=1000, ge=200, le=4000)
    ingest_chunk_overlap_chars: int = Field(default=150, ge=0, le=1000)
    # a document with more chunks than this fails (protects the Knowledge Base from a runaway spreadsheet)
    ingest_max_chunks: int = Field(default=3000, ge=1)
    # "none"    = stop after chunking (status "chunked"; review the chunks, nothing leaves the server)
    # "fake"    = pretend to upload and index (tests / development; refused in production)
    # "bedrock" = upload chunk files + .metadata.json to S3 and index them with IngestKnowledgeBaseDocuments
    kb_writer_provider: Literal["none", "fake", "bedrock"] = "none"
    # bedrock writer: bucket and key prefix of the chunk files, and the data source (chunking strategy NONE)
    # in BEDROCK_KB_ID that reads that prefix. AWS_REGION is shared with the rest of the app.
    ingest_s3_bucket: str = ""
    ingest_s3_prefix: str = "chunks/"
    bedrock_kb_data_source_id: str = ""
    # a document still not indexed after this long fails
    ingest_kb_timeout_minutes: float = Field(default=30, gt=0)

    @model_validator(mode="after")
    def _check_aws_settings(self) -> "Settings":
        """Fail at startup with a clear message instead of on the first chat message."""
        if self.admin_email:
            if "@" not in self.admin_email:
                raise ValueError("ADMIN_EMAIL must be an email address")
            if len(self.admin_password.get_secret_value()) < ADMIN_PASSWORD_MIN_LENGTH:
                raise ValueError(
                    f"ADMIN_EMAIL is set, so ADMIN_PASSWORD must be at least {ADMIN_PASSWORD_MIN_LENGTH} "
                    'characters (generate one: python -c "import secrets; print(secrets.token_urlsafe(18))")'
                )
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
        if self.kb_writer_provider == "bedrock":
            missing = [
                name
                for name, value in (
                    ("INGEST_S3_BUCKET", self.ingest_s3_bucket),
                    ("BEDROCK_KB_ID", self.bedrock_kb_id),
                    ("BEDROCK_KB_DATA_SOURCE_ID", self.bedrock_kb_data_source_id),
                    ("AWS_REGION", self.aws_region),
                )
                if not value
            ]
            if missing:
                raise ValueError(f"KB_WRITER_PROVIDER=bedrock needs {', '.join(missing)}")
        if self.ingest_s3_prefix and not self.ingest_s3_prefix.endswith("/"):
            raise ValueError('INGEST_S3_PREFIX must be empty or end with "/" (e.g. "chunks/")')
        if self.ingest_chunk_overlap_chars >= self.ingest_chunk_max_chars:
            raise ValueError("INGEST_CHUNK_OVERLAP_CHARS must be smaller than INGEST_CHUNK_MAX_CHARS")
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
                    ("KB_WRITER_PROVIDER", self.kb_writer_provider, "fake"),  # "none" is allowed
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
