"""Context budget: how much conversation history fits in one model call.

Token counts are ESTIMATED from the text (no API call, no tokenizer download). Armenian is expensive: a real
answer of 1,025 Armenian letters + 287 other characters was 878 Bedrock input tokens, i.e. ~0.77 tokens per
Armenian letter. The estimate rounds up (0.8 per Armenian letter, 0.3 per other character, + a few tokens per
message for the role), so the real count stays below it.

The reply itself is not part of this budget: LLM_MAX_TOKENS keeps room for it separately (app/chat/ai/llm.py).
"""

import re

_ARMENIAN = re.compile("[԰-֏ﬓ-ﬗ]")
ARMENIAN_TOKENS_PER_CHAR = 0.8
OTHER_TOKENS_PER_CHAR = 0.3
TOKENS_PER_MESSAGE = 4  # role + separators


def estimate_tokens(text: str) -> int:
    armenian = len(_ARMENIAN.findall(text))
    return int(armenian * ARMENIAN_TOKENS_PER_CHAR + (len(text) - armenian) * OTHER_TOKENS_PER_CHAR) + 1


def message_tokens(turn: dict) -> int:
    return estimate_tokens(turn.get("content", "")) + TOKENS_PER_MESSAGE


def fit_history(history: list[dict], budget: int) -> list[dict]:
    """The NEWEST turns of `history` (oldest first, as given) whose estimated tokens fit in `budget`.

    Whole messages only: the newest message that doesn't fit stops the walk, so the kept history is always a
    contiguous recent part of the conversation (no gaps a model could misread).
    """
    kept: list[dict] = []
    used = 0
    for turn in reversed(history):
        cost = message_tokens(turn)
        if used + cost > budget:
            break
        kept.append(turn)
        used += cost
    kept.reverse()
    return kept
