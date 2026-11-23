"""Everything about emergencies: the detection (used by the guardrails node) and the emergency node.

Detection runs BEFORE the Bedrock guardrail, so an emergency is never blocked.
EMERGENCY_PROVIDER:
  "fake" = keyword list in Armenian and English (development only: misses many phrasings)
  "llm"  = small Bedrock model, temperature 0, structured output {emergency: bool}
If the LLM check fails or times out, the keyword list is used as a backstop (and the guardrails node flags
"emergency_check_error"), so a broken check never hides an obvious emergency. The keyword list is also run
on questions the Bedrock guardrail blocks as "harmful" (see nodes/guardrails.py).
"""

import asyncio
import logging
from functools import lru_cache
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from app.ai.prompt_files import load_prompt, prompt_version
from app.ai.state import ChatState
from app.core.settings import get_settings

log = logging.getLogger(__name__)

CHECK_PROMPT_FILE = "emergency_check.md"
CONTEXT_MESSAGES = 2

# Lower-case substrings. The only check with EMERGENCY_PROVIDER=fake (development), and the BACKSTOP when the
# LLM check fails or the guardrail blocks a message as harmful. Prefer phrases that are rarely harmless.
KEYWORDS = (
    # unconscious / not breathing / not responding
    "unconscious", "unresponsive", "not breathing", "isn't breathing", "stopped breathing", "can't breathe",
    "not responding", "won't wake up", "wont wake up", "doesn't wake up", "not waking up", "turning blue",
    "ուշագնաց", "ուշաթափ", "չի շնչում", "շնչել չի կարողանում", "չի արթնանում", "չի զարթնում",
    "չի արձագանքում", "կապտել",
    # swallowed pills / poison / battery
    "swallowed pills", "swallowed medicine", "swallowed poison", "swallowed a battery", "button battery",
    "poison", "overdose", "դեղահաբ", "դեղ է կուլ", "դեղերից է կուլ", "թունավոր", "թույն է", "մարտկոց",
    # seizure / choking
    "seizure", "convulsion", "choking", "ցնցումներ", "ջղաձգ", "նոպա", "խեղդվում",
    # heavy bleeding
    "heavy bleeding", "bleeding heavily", "won't stop bleeding", "արյունահոս",
    # suicide / self-harm
    "suicide", "suicidal", "kill myself", "want to die", "end my life", "hurt myself", "harm myself",
    "self-harm", "self harm",
    "ինքնասպան", "ինքնավնաս", "չեմ ուզում ապրել", "ուզում եմ մեռնել", "մեռնել եմ ուզում", "ինձ վնաս տալ",
    "ինձ վնասել",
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
        "prompt_versions": {"emergency": prompt_version(f"emergency_{language}.md")},
        "status": "answered",
        "citations": [],
        "referral": {"kind": "medical", "urgent": True},
        "review_flags": ["emergency"],
    }


def _message(language: str) -> str:
    return load_prompt(f"emergency_{language}.md").strip()


# ---------- the detection (called by the guardrails node) ----------


class EmergencyResult(BaseModel):
    emergency: bool = Field(description="true if someone may be in immediate danger right now")


async def check_emergency(question: str, history: list[dict]) -> tuple[bool, bool]:
    """(is_emergency, check_failed). When the check fails, the keyword backstop decides."""
    settings = get_settings()
    try:
        if settings.emergency_provider == "fake":
            return keyword_check(question), False
        found = await asyncio.wait_for(
            _llm_check(question, history), timeout=settings.guardrail_timeout_seconds
        )
        return found, False
    except Exception as exc:  # fail safe: a broken check must not break the chat or hide an emergency
        log.warning("Emergency check failed (%s); using the keyword check instead", type(exc).__name__)
        return safe_keyword_check(question), True


async def is_emergency(question: str, history: list[dict]) -> bool:
    return (await check_emergency(question, history))[0]


def keyword_check(question: str) -> bool:
    """True if the message contains one of the emergency KEYWORDS."""
    text = question.lower()
    return any(keyword in text for keyword in KEYWORDS)


def safe_keyword_check(question: str) -> bool:
    """keyword_check() that never raises (it is the last line of defence)."""
    try:
        return keyword_check(question)
    except Exception as exc:
        log.error("Keyword emergency check failed (%s)", type(exc).__name__)
        return False


def _check_prompt() -> str:
    return load_prompt(CHECK_PROMPT_FILE)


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
