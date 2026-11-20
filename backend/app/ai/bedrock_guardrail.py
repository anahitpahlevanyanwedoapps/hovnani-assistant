"""Thin wrapper around Amazon Bedrock ApplyGuardrail (boto3 "bedrock-runtime").

The guardrail itself lives in AWS (content filters incl. prompt attacks, denied topics, PII masking).
It can only allow / block / mask; emergencies are handled by our own code (app/ai/emergency.py).

Credentials: the default AWS chain (AWS_PROFILE locally, the instance IAM role on EC2). Never keys in code.
IAM permission needed: bedrock:ApplyGuardrail on the guardrail ARN.
"""

import asyncio
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Literal

from app.ai.state import GuardReason
from app.core.settings import get_settings

Source = Literal["INPUT", "OUTPUT"]


@dataclass(frozen=True)
class GuardrailCheck:
    intervened: bool = False
    blocked: bool = False
    # set when the guardrail only masked something (e.g. an email address) and blocked nothing
    masked_text: str | None = None
    reason: GuardReason = "none"
    # what triggered: filter types / topic names / PII types. Never the matched user text.
    filters: list[str] = field(default_factory=list)


NOT_INTERVENED = GuardrailCheck()


@lru_cache
def _client() -> Any:
    import boto3  # imported lazily: slow, and not needed when GUARDRAIL_PROVIDER=none
    from botocore.config import Config

    settings = get_settings()
    timeout = settings.guardrail_timeout_seconds
    return boto3.client(
        "bedrock-runtime",
        region_name=settings.aws_region,
        config=Config(connect_timeout=timeout, read_timeout=timeout, retries={"max_attempts": 2}),
    )


async def apply_guardrail(text: str, source: Source) -> GuardrailCheck:
    """Check `text` with the configured guardrail. Raises on AWS errors / timeout; the caller decides."""
    settings = get_settings()
    if settings.guardrail_provider == "none":
        return NOT_INTERVENED

    def call() -> dict:
        return _client().apply_guardrail(
            guardrailIdentifier=settings.bedrock_guardrail_id,
            guardrailVersion=settings.bedrock_guardrail_version,
            source=source,
            content=[{"text": {"text": text}}],
        )

    response = await asyncio.wait_for(asyncio.to_thread(call), timeout=settings.guardrail_timeout_seconds)
    return parse_response(response)


def parse_response(response: dict) -> GuardrailCheck:
    """Turn an ApplyGuardrail response into a GuardrailCheck."""
    if response.get("action") != "GUARDRAIL_INTERVENED":
        return NOT_INTERVENED

    blocked = False
    filters: list[str] = []
    reasons: set[str] = set()

    def hit(entry: dict, name: str, reason: str | None) -> None:
        nonlocal blocked
        action = entry.get("action")
        if action in (None, "NONE"):  # detected only (detect mode), nothing done
            return
        if action == "BLOCKED":
            blocked = True
        filters.append(name)
        if reason:
            reasons.add(reason)

    for assessment in response.get("assessments", []):
        for f in assessment.get("contentPolicy", {}).get("filters", []):
            ftype = f.get("type", "UNKNOWN")
            hit(f, ftype, "prompt_injection" if ftype == "PROMPT_ATTACK" else "harmful")
        for t in assessment.get("topicPolicy", {}).get("topics", []):
            hit(t, t.get("name", "topic"), "denied_topic")
        words = assessment.get("wordPolicy", {})
        for w in words.get("managedWordLists", []):
            hit(w, w.get("type", "MANAGED_WORDS"), "harmful")
        for w in words.get("customWords", []):
            hit(w, "CUSTOM_WORD", "harmful")  # never the matched word itself
        sensitive = assessment.get("sensitiveInformationPolicy", {})
        for p in sensitive.get("piiEntities", []):
            hit(p, p.get("type", "PII"), None)  # masking only; "match" holds user text and is ignored
        for r in sensitive.get("regexes", []):
            hit(r, r.get("name", "REGEX"), None)

    if not blocked:
        outputs = response.get("outputs") or []
        masked = outputs[0].get("text") if outputs else None
        return GuardrailCheck(intervened=True, blocked=False, masked_text=masked, filters=filters)

    # most specific first
    reason: GuardReason = "harmful"
    for candidate in ("prompt_injection", "denied_topic", "harmful"):
        if candidate in reasons:
            reason = candidate  # type: ignore[assignment]
            break
    return GuardrailCheck(intervened=True, blocked=True, reason=reason, filters=filters)
