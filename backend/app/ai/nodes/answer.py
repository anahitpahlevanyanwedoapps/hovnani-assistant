"""The `answer` node: answers ONLY from the numbered Knowledge Base passages, with [n] citations.

System prompt = prompts/system_hy.md + the collection's answer_rules + citation rules.
General mode (no passages, only with ALLOW_GENERAL_ANSWERS=true, development): says no sources were
found and keeps it short.
After the model answers: the [n] markers actually used become `citations` (frontend Citation shape);
markers that match no passage are removed from the text.
"""

import re

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from app.ai.collections import get_collection
from app.ai.llm import get_llm
from app.ai.prompt_files import load_prompt, prompt_version
from app.ai.state import ChatState, Citation, Passage

PROMPT_FILE = "system_hy.md"
LANGUAGE_NAMES = {"hy": "Armenian (հայերեն)", "en": "English"}

CITATION_RULES = """## Sources and citations
- Use ONLY the numbered source passages given with the question. Do not add facts from outside them.
- After each claim, put the number of the passage it comes from, like [1] or [2][3].
- If the passages don't answer the question, say so clearly; do not guess or add general knowledge.
- Never invent sources or passage numbers."""

GENERAL_RULES = """## No sources found
No source passages were found for this question. Start the answer by saying that no sources were found
for it, then give a short, general and careful answer. Do not use [n] markers."""

# [1]   [2][3]   [1, 2]
MARKER = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")


async def answer(state: ChatState) -> ChatState:
    """Ask the LLM (async ainvoke, so LangGraph can stream its tokens), then extract the citations."""
    passages: list[Passage] = state.get("passages", [])  # type: ignore[assignment]
    collection = get_collection(state.get("collection"))
    messages: list[BaseMessage] = [
        SystemMessage(content=_system_prompt(state.get("language", "hy"), collection, bool(passages))),
        *_history_messages(state.get("history", [])),
        HumanMessage(content=_with_passages(state["question"], passages)),
    ]
    response = await get_llm().ainvoke(messages)

    text, citations = extract_citations(response.text, passages)
    update: ChatState = {
        "answer": text,
        "citations": citations,
        "prompt_versions": {"answer": prompt_version(PROMPT_FILE)},
    }
    # passages were there but none was cited: the sources didn't cover it -> suggest the specialist
    if passages and not citations and collection and collection.specialist_kind and not state.get("referral"):
        update["referral"] = {"kind": collection.specialist_kind, "urgent": False}
    return update


def extract_citations(text: str, passages: list[Passage]) -> tuple[str, list[Citation]]:
    """Citations for the [n] markers used (in order of first use, deduplicated); unknown markers removed."""
    cited: list[Citation] = []
    seen: set[str] = set()

    def replace(match: re.Match) -> str:
        kept = []
        for number in (int(n) for n in re.split(r"\s*,\s*", match.group(1))):
            if 1 <= number <= len(passages):
                kept.append(f"[{number}]")
                passage = passages[number - 1]
                if passage["id"] not in seen:
                    seen.add(passage["id"])
                    cited.append(_to_citation(passage))
        return "".join(kept)

    cleaned = MARKER.sub(replace, text)
    cleaned = re.sub(
        r"[ \t]+([.,;:!?։])", r"\1", cleaned
    )  # space left before punctuation by a removed marker
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip(), cited


def _to_citation(p: Passage) -> Citation:
    return Citation(
        id=p["id"],
        sourceTitle=p["source_title"],
        author=p.get("author"),
        page=p.get("page"),
        collection=p["collection"],
        url=p.get("url"),
    )


def _base_prompt() -> str:
    return load_prompt(PROMPT_FILE)


def _system_prompt(language: str, collection, has_passages: bool) -> str:
    parts = [_base_prompt().replace("{language}", LANGUAGE_NAMES.get(language, LANGUAGE_NAMES["hy"]))]
    if collection and collection.answer_rules:
        rules = "\n".join(f"- {r}" for r in collection.answer_rules)
        parts.append(f"## Rules for this topic ({collection.name_en})\n{rules}")
    parts.append(CITATION_RULES if has_passages else GENERAL_RULES)
    return "\n\n".join(parts)


def _history_messages(history: list[dict]) -> list[BaseMessage]:
    out: list[BaseMessage] = []
    for turn in history:
        cls = AIMessage if turn.get("role") == "assistant" else HumanMessage
        out.append(cls(content=turn.get("content", "")))
    return out


def _with_passages(question: str, passages: list[Passage]) -> str:
    if not passages:
        return question
    blocks = []
    for i, p in enumerate(passages, start=1):
        meta = [p.get("source_title"), p.get("author")]
        if p.get("page"):
            meta.append(f"p. {p['page']}")
        blocks.append(f"[{i}] ({', '.join(str(m) for m in meta if m)})\n{p.get('text', '')}")
    return "Source passages:\n\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question}"
