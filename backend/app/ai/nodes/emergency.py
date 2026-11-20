from functools import cache
from pathlib import Path

from app.ai.state import ChatState

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"


def emergency(state: ChatState) -> ChatState:
    """Fixed emergency message (who to call right now) in the user's language. No model call, so it's
    instant and always the same reviewed text."""
    language = "en" if state.get("language") == "en" else "hy"
    return {
        "answer": _message(language),
        "status": "answered",
        "citations": [],
        "referral": {"kind": "medical", "urgent": True},
    }


@cache
def _message(language: str) -> str:
    return (PROMPTS_DIR / f"emergency_{language}.md").read_text(encoding="utf-8").strip()
