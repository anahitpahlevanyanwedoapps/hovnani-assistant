"""The `answer` node: answers ONLY from the numbered Knowledge Base passages, with [n] citations.

System prompt = prompts/system_hy.md + the collection's answer_rules + a "Situation" block from the
`analyze` node (age / age group / grade, context, already tried, goal; empty fields left out) + citation
rules.
General mode (no passages, only with ALLOW_GENERAL_ANSWERS=true, development): says no sources were
found and keeps it short.
After the model answers: the [n] markers actually used become `citations` (frontend Citation shape);
markers that match no passage are removed from the text.
"""

import logging
import re

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from app.chat.ai.budget import estimate_tokens, fit_history, message_tokens
from app.chat.ai.facts import fact_given
from app.chat.ai.llm import get_llm, hit_token_limit
from app.chat.ai.prompt_files import load_prompt, prompt_version
from app.chat.ai.state import ChatState, Citation, Passage
from app.core.settings import get_settings
from app.knowledge.collections import get_collection

log = logging.getLogger(__name__)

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
    system = _system_prompt(
        state.get("language", "hy"), collection, bool(passages), state.get("analysis"), state.get("summary")
    )
    history = state.get("history", [])
    earlier_replies = any(t.get("role") == "assistant" for t in history)
    question = _with_passages(state["question"], passages, earlier_replies)
    kept = history_within_budget(history, system, question)
    if len(kept) < len(history):
        log.info("answer: context budget kept %s of %s history messages", len(kept), len(history))
    messages: list[BaseMessage] = [
        SystemMessage(content=system),
        *_history_messages(kept),
        HumanMessage(content=question),
    ]
    response = await get_llm().ainvoke(messages)

    text, citations = extract_citations(response.text, passages)
    update: ChatState = {
        "answer": text,
        "citations": citations,
        "prompt_versions": {"answer": prompt_version(PROMPT_FILE)},
        "context": context_info(system, question, history, kept, len(passages), bool(state.get("summary"))),
    }
    if hit_token_limit(response):  # the user still gets it, a reviewer sees it was cut off
        log.warning("answer: reply hit LLM_MAX_TOKENS=%s and is cut off", get_settings().llm_max_tokens)
        update["review_flags"] = ["answer_truncated"]
    # passages were there but none was cited: the sources didn't cover it -> suggest the specialist
    if passages and not citations and collection and collection.specialist_kind and not state.get("referral"):
        update["referral"] = {"kind": collection.specialist_kind, "urgent": False}
    return update


def history_within_budget(history: list[dict], system: str, question: str) -> list[dict]:
    """The newest history messages that fit in LLM_CONTEXT_BUDGET after the system prompt and the question
    with its passages (those always go in; the reply room LLM_MAX_TOKENS is kept separately)."""
    left = get_settings().llm_context_budget - estimate_tokens(system) - estimate_tokens(question)
    return fit_history(history, max(left, 0))


def context_info(
    system: str, question: str, history: list[dict], kept: list[dict], passages: int, summary: bool
) -> dict:
    """How the answer call's context was built (estimated tokens, counts; no text) for the trace."""
    settings = get_settings()
    system_tokens = estimate_tokens(system)
    question_tokens = estimate_tokens(question)  # with the passages
    history_tokens = sum(message_tokens(t) for t in kept)
    return {
        "budget": settings.llm_context_budget,
        "reply_reserved": settings.llm_max_tokens,
        "system_tokens": system_tokens,
        "question_tokens": question_tokens,
        "history_tokens": history_tokens,
        "used_tokens": system_tokens + question_tokens + history_tokens,
        "history_kept": len(kept),
        "history_total": len(history),
        "passages": passages,
        "summary": summary,
    }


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


def _system_prompt(
    language: str, collection, has_passages: bool, analysis: dict | None = None, summary: str | None = None
) -> str:
    parts = [_base_prompt().replace("{language}", LANGUAGE_NAMES.get(language, LANGUAGE_NAMES["hy"]))]
    if collection and collection.answer_rules:
        rules = "\n".join(f"- {r}" for r in collection.answer_rules)
        parts.append(f"## Rules for this topic ({collection.name_en})\n{rules}")
    situation = situation_block(analysis, collection.required_facts if collection else [])
    if situation:
        parts.append(situation)
    if summary:
        parts.append(SUMMARY_HEADING + "\n" + summary)
    parts.append(CITATION_RULES if has_passages else GENERAL_RULES)
    return "\n\n".join(parts)


AGE_GROUP_NAMES = {
    "baby": "baby (0–1 years)",
    "toddler": "toddler (1–3 years)",
    "preschool": "preschool (3–6 years)",
    "school": "school age (6–12 years)",
    "teen": "teenager (12–18 years)",
}
FACT_NAMES = {"child_age": "the child's age", "grade": "the school grade"}


def situation_block(analysis: dict | None, required_facts: list[str] | tuple = ()) -> str:
    """What the parent told us (from `analyze`), as a short block for the system prompt. "" if nothing."""
    a = analysis or {}
    lines = []
    if a.get("child_age") is not None:
        lines.append(f"- Child's age: {a['child_age']:g} years")
    if a.get("age_group"):
        lines.append(f"- Age group: {AGE_GROUP_NAMES.get(a['age_group'], a['age_group'])}")
    if a.get("age_remembered"):
        lines.append("- The age is remembered from an earlier conversation (the parent did not repeat it)")
    if a.get("grade") is not None:
        lines.append(f"- School grade: {a['grade']}")
    if a.get("context"):
        lines.append("- Context: " + "; ".join(a["context"]))
    if a.get("already_tried"):
        lines.append("- Already tried: " + "; ".join(a["already_tried"]))
    if a.get("goal"):
        lines.append(f"- Goal: {a['goal']}")
    unknown = [FACT_NAMES[f] for f in required_facts if f in FACT_NAMES and not fact_given(f, a)]
    if unknown and a.get("age_dependent"):
        lines.append("- Not known (do not ask for it): " + ", ".join(unknown))
    if not lines:
        return ""
    return "## Situation (from the parent's messages; not a source, never cite it)\n" + "\n".join(lines)


def _history_messages(history: list[dict]) -> list[BaseMessage]:
    """Earlier turns as chat messages. An earlier answer loses its [n] markers: they pointed at THAT answer's
    passages, and the same numbers mean other passages now (the model could cite a claim to the wrong one)."""
    out: list[BaseMessage] = []
    for turn in history:
        content = turn.get("content", "")
        if turn.get("role") == "assistant":
            out.append(AIMessage(content=strip_markers(content)))
        else:
            out.append(HumanMessage(content=content))
    return out


def strip_markers(text: str) -> str:
    """'Same time [1]։ Calm [2][3].' -> 'Same time։ Calm.'"""
    text = MARKER.sub("", text)
    text = re.sub(r"[ \t]+([.,;:!?։])", r"\1", text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


# the running summary of the older messages (app/chat/ai/summary.py), shown like the situation block
SUMMARY_HEADING = (
    "## Earlier in this conversation (summary of older messages; context only, not a source, "
    "may be outdated; never cite it)"
)

EARLIER_REPLIES_NOTE = (
    "The assistant replies above are earlier answers: they are NOT sources and may be outdated. "
    "Base the answer only on these source passages."
)


def _with_passages(question: str, passages: list[Passage], earlier_replies: bool = False) -> str:
    """The last user turn: the numbered passages, then the question. With earlier assistant replies in the
    history, a note first says they are not sources (the current passages win; system prompt rule)."""
    if not passages:
        return question
    blocks = []
    for i, p in enumerate(passages, start=1):
        meta = [p.get("source_title"), p.get("author")]
        if p.get("page"):
            meta.append(f"p. {p['page']}")
        blocks.append(f"[{i}] ({', '.join(str(m) for m in meta if m)})\n{p.get('text', '')}")
    note = EARLIER_REPLIES_NOTE + "\n\n" if earlier_replies else ""
    return note + "Source passages:\n\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question}"
