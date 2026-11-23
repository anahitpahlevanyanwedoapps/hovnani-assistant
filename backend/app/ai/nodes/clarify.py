"""The `clarify` node: the message is too vague to search ("Երեխաս...", "help"), so ask ONE short
clarifying question. No advice, no Knowledge Base. The reply goes through output_check.

LLM_PROVIDER "fake": a fixed question. "bedrock": the main model with prompts/clarify.md
(on a model error, e.g. throttling, the fixed question is used).
"""

import logging

from langchain_core.messages import HumanMessage, SystemMessage

from app.ai.collections import topics_text
from app.ai.llm import get_llm
from app.ai.prompt_files import load_prompt, prompt_version
from app.ai.state import ChatState
from app.core.settings import get_settings

log = logging.getLogger(__name__)

PROMPT_FILE = "clarify.md"
LANGUAGE_NAMES = {"hy": "Armenian (հայերեն)", "en": "English"}

FAKE = {
    "hy": "Կպատմե՞ք մի փոքր ավելին՝ ինչի՞ մասին է հարցը, և քանի՞ տարեկան է երեխան։",
    "en": "Could you tell me a bit more: what is the question about, and how old is the child?",
}


async def clarify(state: ChatState) -> ChatState:
    language = "en" if state.get("language") == "en" else "hy"

    if get_settings().llm_provider == "fake":
        text = FAKE[language]
    else:
        system = (
            _prompt()
            .replace("{language}", LANGUAGE_NAMES[language])
            .replace("{topics}", topics_text(language))
        )
        try:
            response = await get_llm().ainvoke(
                [SystemMessage(content=system), HumanMessage(content=state["question"])]
            )
            text = response.text.strip()
        except Exception as exc:  # a greeting / clarifying question must not fail the whole message
            log.warning("clarify: model call failed (%s); using the fixed text", type(exc).__name__)
            text = FAKE[language]
    return {
        "answer": text,
        "status": "answered",
        "citations": [],
        "prompt_versions": {"clarify": prompt_version(PROMPT_FILE)},
    }


def _prompt() -> str:
    return load_prompt(PROMPT_FILE)
