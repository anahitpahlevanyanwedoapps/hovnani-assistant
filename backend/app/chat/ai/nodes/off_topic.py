from app.chat.ai.state import ChatState
from app.knowledge.collections import topics_text

TEXT = {
    "hy": "Ես կարող եմ օգնել {topics} թեմաներով հարցերում։ Խնդրում եմ հարցրեք այս թեմաներից որևէ մեկի մասին։",
    "en": "I can help with questions about {topics}. Please ask about one of these topics.",
}


def off_topic(state: ChatState) -> ChatState:
    """A real question outside every enabled collection (or no confident collection). Fixed text, no LLM."""
    language = "en" if state.get("language") == "en" else "hy"
    return {
        "answer": TEXT[language].format(topics=topics_text(language)),
        "status": "answered",
        "citations": [],
    }
