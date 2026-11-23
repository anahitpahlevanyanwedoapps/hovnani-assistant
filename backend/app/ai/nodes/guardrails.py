"""Input guardrails: the `guardrails` node and the Amazon Bedrock guardrail wrapper it uses.

The Bedrock guardrail itself lives in AWS (content filters incl. prompt attacks, denied topics, PII
handling). It can only allow / block / mask; emergencies are handled by our own code (nodes/emergency.py).
`apply_guardrail()` is also used by the output_check node on the answer (source="OUTPUT").

Credentials: the default AWS chain (AWS_PROFILE locally, the instance IAM role on EC2). Never keys in code.
IAM permission needed: bedrock:ApplyGuardrail on the guardrail ARN.
"""

import asyncio
import logging
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Literal

from app.ai.nodes.emergency import check_emergency
from app.ai.state import ChatState, GuardReason, make_guard
from app.core.settings import get_settings

log = logging.getLogger(__name__)

MAX_QUESTION_CHARS = 2000


async def guardrails(state: ChatState) -> ChatState:
    """Decide allow / block / emergency for the question. Stops at the first hit:

    a) empty or longer than 2000 chars             -> block (invalid_input)
    b) our emergency check (before the guardrail!) -> emergency
    c) Bedrock guardrail on the question (INPUT)   -> block with its reason/filters, else allow
    d) guardrail call failed / timed out           -> allow (guardrail_error): fail-open, so a technical
                                                      error never blocks a real parent

    Logs decision, reason and filters, never the question text.
    """
    question = state.get("question", "").strip()

    if not question or len(question) > MAX_QUESTION_CHARS:
        return _decide(make_guard("block", "invalid_input"), status="blocked")

    emergency, check_failed = await check_emergency(question, state.get("history", []))
    flags = ["emergency_check_error"] if check_failed else []
    if emergency:
        return _decide(make_guard("emergency", "emergency"), flags=flags)

    try:
        check = await apply_guardrail(question, "INPUT")
    except Exception as exc:
        log.warning("Input guardrail failed (%s); allowing the question (fail-open)", type(exc).__name__)
        return _decide(make_guard("allow", "guardrail_error"), flags=[*flags, "guardrail_error"])

    if check.blocked:
        return _decide(make_guard("block", check.reason, check.filters), status="blocked", flags=flags)
    return _decide(make_guard("allow", "none", check.filters), flags=flags)


def _decide(guard: dict, status: str | None = None, flags: list[str] | None = None) -> ChatState:
    log.info(
        "guardrails: decision=%s reason=%s filters=%s", guard["decision"], guard["reason"], guard["filters"]
    )
    update: ChatState = {"guard": guard}
    if status:
        update["status"] = status  # type: ignore[typeddict-item]
    if flags:
        update["review_flags"] = flags
    return update


# ---------- Amazon Bedrock ApplyGuardrail wrapper ----------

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
