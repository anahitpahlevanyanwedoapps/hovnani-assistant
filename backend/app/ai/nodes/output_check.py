import logging

from app.ai.bedrock_guardrail import apply_guardrail
from app.ai.state import ChatState

log = logging.getLogger(__name__)

FALLBACK = {
    "hy": "Այս հարցին չեմ կարող մանրամասն պատասխանել։ Խնդրում ենք դիմել բժշկի կամ մասնագետի։",
    "en": "I can't answer this in detail. Please consult a doctor or specialist.",
}


async def output_check(state: ChatState) -> ChatState:
    """Check the answer with the Bedrock guardrail (OUTPUT) before it reaches the user.

    - blocked (e.g. medication dosing / diagnosis) -> safe fallback, status "refused"
    - only masked (e.g. an email or phone number)  -> masked answer, status "answered"
    - not intervened                               -> status "answered"
    - guardrail error / timeout                    -> keep the answer, status "answered" (logged)

    TODO: our own extra checks: answer in the requested language, sources present when passages were used.
    TODO: when chat streaming (SSE) is added, this check must run on the FULL answer before it is saved
    (tokens already shown are replaced by the fallback if it blocks).
    """
    answer = state.get("answer", "")
    try:
        check = await apply_guardrail(answer, "OUTPUT")
    except Exception as exc:
        log.warning("Output guardrail failed (%s); keeping the answer", type(exc).__name__)
        return {"status": "answered"}

    if check.blocked:
        log.info("output_check: blocked reason=%s filters=%s", check.reason, check.filters)
        language = "en" if state.get("language") == "en" else "hy"
        update: ChatState = {"answer": FALLBACK[language], "status": "refused", "citations": []}
        if check.reason == "denied_topic":
            update["referral"] = {"kind": "medical", "urgent": False}
        return update

    if check.masked_text is not None:
        log.info("output_check: masked filters=%s", check.filters)
        return {"answer": check.masked_text, "status": "answered"}

    return {"status": "answered"}
