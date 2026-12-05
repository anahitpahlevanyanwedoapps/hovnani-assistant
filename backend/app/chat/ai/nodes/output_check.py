"""The `output_check` node: checks the answer before it reaches the user.

1. Bedrock guardrail on the answer (source=OUTPUT):
   - blocked (e.g. medication dosing / diagnosis) -> safe fallback, status "refused", no citations
                                                     (+ medical referral for a denied topic)
   - only masked (e.g. an email or phone number)  -> masked answer, status "answered"
   - not intervened                               -> status "answered"
   - guardrail error / timeout                    -> keep the answer, status "answered" (logged)
2. Our own checks (only when not blocked; they log warnings, they don't change the answer):
   - language: for "hy" at least 30% of the letters should be Armenian; for "en" at least 30% Latin
   - sources: passages were used but nothing was cited
An existing referral (from route / answer) is only replaced when the guardrail blocked.
Review flags: output_blocked, output_guardrail_error, language_mismatch, no_citations.
Sets `confidence` (app/chat/ai/confidence.py) after these checks.

TODO: one retry asking for the right language when the language check fails.
TODO: when chat streaming (SSE) is added, this check must run on the FULL answer before it is saved
(tokens already shown are replaced by the fallback if it blocks).
"""

import logging

from app.chat.ai.confidence import compute_confidence
from app.chat.ai.nodes.guardrails import apply_guardrail
from app.chat.ai.state import ChatState

log = logging.getLogger(__name__)

FALLBACK = {
    "hy": "Այս հարցին չեմ կարող մանրամասն պատասխանել։ Խնդրում ենք դիմել բժշկի կամ մասնագետի։",
    "en": "I can't answer this in detail. Please consult a doctor or specialist.",
}
MIN_LANGUAGE_SHARE = 0.3


async def output_check(state: ChatState) -> ChatState:
    answer = state.get("answer", "")
    language = "en" if state.get("language") == "en" else "hy"
    update: ChatState = {"status": "answered"}

    flags: list[str] = []

    try:
        check = await apply_guardrail(answer, "OUTPUT")
    except Exception as exc:
        log.warning("Output guardrail failed (%s); keeping the answer", type(exc).__name__)
        check = None
        flags.append("output_guardrail_error")

    if check is not None and check.blocked:
        log.info("output_check: blocked reason=%s filters=%s", check.reason, check.filters)
        blocked: ChatState = {
            "answer": FALLBACK[language],
            "status": "refused",
            "citations": [],
            "review_flags": ["output_blocked"],
            "confidence": "none",
        }
        if check.reason == "denied_topic":
            blocked["referral"] = {"kind": "medical", "urgent": False}
        return blocked

    if check is not None and check.masked_text is not None:
        log.info("output_check: masked filters=%s", check.filters)
        answer = check.masked_text
        update["answer"] = answer

    share = language_share(answer, language)
    if share is not None and share < MIN_LANGUAGE_SHARE:
        log.warning("output_check: answer may not be in %s (%.0f%% of letters)", language, share * 100)
        flags.append("language_mismatch")
    if state.get("passages") and not state.get("citations"):
        log.warning("output_check: %d passages were given but the answer cites none", len(state["passages"]))
        flags.append("no_citations")
    if flags:
        update["review_flags"] = flags
    all_flags = [*(state.get("review_flags") or []), *flags]
    update["confidence"] = compute_confidence({**state, **update, "review_flags": all_flags})
    return update


def language_share(text: str, language: str) -> float | None:
    """Share of letters in the expected script (Armenian or Latin); None if there are no letters."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return None
    if language == "hy":
        matching = sum(1 for c in letters if "Ա" <= c <= "֏" or "ﬓ" <= c <= "ﬗ")
    else:
        matching = sum(1 for c in letters if c.isascii())
    return matching / len(letters)
