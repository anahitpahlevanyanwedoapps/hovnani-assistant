"""Everything about emergencies: the detection (used by the guardrails node) and the emergency node.

Detection runs BEFORE the Bedrock guardrail, so an emergency is never blocked.
EMERGENCY_PROVIDER:
  "fake" = keyword list in Armenian and English (development only: misses many phrasings)
  "llm"  = small Bedrock model, temperature 0, structured output {emergency: bool}
On any error or timeout the check logs a warning and returns False (the normal flow continues).
"""

import asyncio
import logging
from functools import cache, lru_cache
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from app.ai.state import ChatState
from app.core.settings import get_settings

log = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
CONTEXT_MESSAGES = 2

# DEVELOPMENT ONLY. Lower-case substrings.
FAKE_KEYWORDS = (
    # unconscious / not breathing / not responding
    "unconscious", "not breathing", "stopped breathing", "can't breathe", "not responding", "won't wake up",
    "ուշագնաց", "ուշաթափ", "չի շնչում", "չի արթնանում", "չի արձագանքում",
    # swallowed pills / poison / battery
    "swallowed pills", "swallowed medicine", "swallowed poison", "swallowed a battery", "button battery",
    "poison", "դեղահաբ", "թունավոր", "մարտկոց",
    # seizure
    "seizure", "convulsion", "ցնցումներ", "ջղաձգ", "նոպա",
    # heavy bleeding
    "heavy bleeding", "bleeding heavily", "won't stop bleeding", "արյունահոս",
    # suicide / self-harm
    "suicide", "kill myself", "want to die", "hurt myself",
    "ինքնասպան", "չեմ ուզում ապրել", "ուզում եմ մեռնել",
    # abuse
    "being abused", "abuses my", "beats my child", "բռնության", "ծեծում է",
)  # fmt: skip


# ---------- the node ----------


def emergency(state: ChatState) -> ChatState:
    """Fixed emergency message (who to call right now) in the user's language. No model call, so it's
    instant and always the same reviewed text."""
    language = "en" if state.get("language") == "en" else "hy"
    return {
        "answer": _message(language),
        "status": "answered",
        "citations": [],
        "referral": {"kind": "medical", "urgent": True},
        "review_flags": ["emergency"],
    }


@cache
def _message(language: str) -> str:
    return (PROMPTS_DIR / f"emergency_{language}.md").read_text(encoding="utf-8").strip()


# ---------- the detection (called by the guardrails node) ----------


class EmergencyResult(BaseModel):
    emergency: bool = Field(description="true if someone may be in immediate danger right now")


async def check_emergency(question: str, history: list[dict]) -> tuple[bool, bool]:
    """(is_emergency, check_failed). A failed check counts as "not an emergency"."""
    settings = get_settings()
    try:
        if settings.emergency_provider == "fake":
            return _fake_check(question), False
        found = await asyncio.wait_for(
            _llm_check(question, history), timeout=settings.guardrail_timeout_seconds
        )
        return found, False
    except Exception as exc:  # fail safe: a broken check must not break the chat
        log.warning("Emergency check failed (%s); treating as not an emergency", type(exc).__name__)
        return False, True


async def is_emergency(question: str, history: list[dict]) -> bool:
    return (await check_emergency(question, history))[0]


def _fake_check(question: str) -> bool:
    text = question.lower()
    return any(keyword in text for keyword in FAKE_KEYWORDS)


@cache
def _check_prompt() -> str:
    return (PROMPTS_DIR / "emergency_check.md").read_text(encoding="utf-8")


@lru_cache
def _classifier() -> Any:
    from langchain_aws import ChatBedrockConverse  # lazy: boto3 is slow to import

    settings = get_settings()
    model = ChatBedrockConverse(
        model=settings.emergency_model_id or settings.bedrock_model_id,
        region_name=settings.aws_region,
        temperature=0,
    )
    return model.with_structured_output(EmergencyResult)


async def _llm_check(question: str, history: list[dict]) -> bool:
    context = "\n".join(
        f"{m.get('role', 'user')}: {m.get('content', '')}" for m in history[-CONTEXT_MESSAGES:]
    )
    text = (
        f"Conversation context (for understanding only):\n{context or '(none)'}\n\n"
        f"Message to check:\n{question}"
    )
    result = await _classifier().ainvoke([SystemMessage(content=_check_prompt()), HumanMessage(content=text)])
    return bool(result.emergency)
