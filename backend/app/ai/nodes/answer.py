from functools import cache
from pathlib import Path

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from app.ai.llm import get_llm
from app.ai.state import ChatState

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
LANGUAGE_NAMES = {"hy": "Armenian (հայերեն)", "en": "English"}


async def answer(state: ChatState) -> ChatState:
    """Ask the LLM. Async, so LangGraph can stream its tokens (stream_mode="messages").

    TODO: return real citations built from the passages the answer actually used.
    """
    language = state.get("language", "hy")
    system = _system_prompt_template().replace("{language}", LANGUAGE_NAMES.get(language, "Armenian"))
    messages: list[BaseMessage] = [
        SystemMessage(content=system),
        *_history_messages(state.get("history", [])),
        HumanMessage(content=_with_passages(state["question"], state.get("passages", []))),
    ]
    response = await get_llm().ainvoke(messages)
    return {"answer": response.text, "citations": []}


@cache
def _system_prompt_template() -> str:
    return (PROMPTS_DIR / "system_hy.md").read_text(encoding="utf-8")


def _history_messages(history: list[dict]) -> list[BaseMessage]:
    out: list[BaseMessage] = []
    for turn in history:
        cls = AIMessage if turn.get("role") == "assistant" else HumanMessage
        out.append(cls(content=turn.get("content", "")))
    return out


def _with_passages(question: str, passages: list[dict]) -> str:
    if not passages:
        return question
    blocks = []
    for i, p in enumerate(passages, start=1):
        meta = ", ".join(str(p[k]) for k in ("source_title", "author", "page") if p.get(k))
        blocks.append(f"[{i}] ({meta})\n{p.get('text', '')}")
    return "Source passages:\n\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question}"
