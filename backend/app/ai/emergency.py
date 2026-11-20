"""Our own emergency detection. Runs BEFORE the Bedrock guardrail, so an emergency is never blocked.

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

from app.core.settings import get_settings

log = logging.getLogger(__name__)

PROMPT_FILE = Path(__file__).resolve().parent / "prompts" / "emergency_check.md"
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


class EmergencyResult(BaseModel):
    emergency: bool = Field(description="true if someone may be in immediate danger right now")


async def is_emergency(question: str, history: list[dict]) -> bool:
    settings = get_settings()
    try:
        if settings.emergency_provider == "fake":
            return _fake_check(question)
        return await asyncio.wait_for(
            _llm_check(question, history), timeout=settings.guardrail_timeout_seconds
        )
    except Exception as exc:  # fail safe: a broken check must not break the chat
        log.warning("Emergency check failed (%s); treating as not an emergency", type(exc).__name__)
        return False


def _fake_check(question: str) -> bool:
    text = question.lower()
    return any(keyword in text for keyword in FAKE_KEYWORDS)


@cache
def _system_prompt() -> str:
    return PROMPT_FILE.read_text(encoding="utf-8")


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
    result = await _classifier().ainvoke(
        [SystemMessage(content=_system_prompt()), HumanMessage(content=text)]
    )
    return bool(result.emergency)
