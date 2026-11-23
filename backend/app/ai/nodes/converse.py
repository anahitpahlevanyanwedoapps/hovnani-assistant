"""The `converse` node: greetings, thanks, goodbyes ("small_talk") and questions about the assistant
("about"). Short, friendly, no advice or facts, no Knowledge Base. The reply goes through output_check.

LLM_PROVIDER "fake": fixed texts. "bedrock": the main model with prompts/converse.md
(on a model error, e.g. throttling, the fixed text is used).
"""

import logging

from langchain_core.messages import HumanMessage, SystemMessage

from app.ai.collections import topics_text
from app.ai.llm import get_llm
from app.ai.prompt_files import load_prompt, prompt_version
from app.ai.state import ChatState
from app.core.settings import get_settings

log = logging.getLogger(__name__)

PROMPT_FILE = "converse.md"
LANGUAGE_NAMES = {"hy": "Armenian (հայերեն)", "en": "English"}

FAKE = {
    "small_talk": {
        "hy": "Բարև ձեզ։ Ուրախ եմ օգնել։ Կարող եք ինձ հարցնել {topics} թեմաներով։",
        "en": "Hello! Happy to help. You can ask me about {topics}.",
    },
    "about": {
        "hy": (
            "Ես Hovnani օգնականն եմ։ Պատասխանում եմ {topics} թեմաներով հարցերին՝ միայն ընտրված "
            "աղբյուրների հիման վրա, և ցույց եմ տալիս աղբյուրները։ Ես չեմ փոխարինում բժշկին կամ մասնագետին։"
        ),
        "en": (
            "I'm the Hovnani assistant. I answer questions about {topics} only from carefully selected "
            "sources, and I show those sources. I don't replace a doctor or specialist."
        ),
    },
}


# what an "about" reply must contain (the model skipped it when it was only a conditional rule)
ABOUT_MUST_SAY = {
    "hy": (
        "The user asked about you. Your reply MUST say, in Armenian: that you answer only from carefully "
        "selected sources, that you show those sources with each answer, and that you do not replace a "
        "doctor or specialist."
    ),
    "en": (
        "The user asked about you. Your reply MUST say: that you answer only from carefully selected "
        "sources, that you show those sources with each answer, and that you do not replace a doctor or "
        "specialist."
    ),
}


async def converse(state: ChatState) -> ChatState:
    language = "en" if state.get("language") == "en" else "hy"
    intent = "about" if (state.get("route") or {}).get("intent") == "about" else "small_talk"
    topics = topics_text(language)

    if get_settings().llm_provider == "fake":
        text = FAKE[intent][language].format(topics=topics)
    else:
        system = (
            _prompt()
            .replace("{intent}", intent)
            .replace("{language}", LANGUAGE_NAMES[language])
            .replace("{topics}", topics)
        )
        if intent == "about":
            system += "\n\n" + ABOUT_MUST_SAY[language]
        try:
            response = await get_llm().ainvoke(
                [SystemMessage(content=system), HumanMessage(content=state["question"])]
            )
            text = response.text.strip()
        except Exception as exc:  # a greeting / clarifying question must not fail the whole message
            log.warning("converse: model call failed (%s); using the fixed text", type(exc).__name__)
            text = FAKE[intent][language].format(topics=topics)
    return {
        "answer": text,
        "status": "answered",
        "citations": [],
        "prompt_versions": {"converse": prompt_version(PROMPT_FILE)},
    }


def _prompt() -> str:
    return load_prompt(PROMPT_FILE)
