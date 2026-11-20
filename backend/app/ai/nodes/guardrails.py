import logging

from app.ai.bedrock_guardrail import apply_guardrail
from app.ai.emergency import is_emergency
from app.ai.state import ChatState, make_guard

log = logging.getLogger(__name__)

MAX_QUESTION_CHARS = 2000


async def guardrails(state: ChatState) -> ChatState:
    """Decide allow / block / emergency for the question. Stops at the first hit:

    a) empty or longer than 2000 chars             -> block (invalid_input)
    b) our emergency check (before the guardrail!) -> emergency
    c) Bedrock guardrail on the question (INPUT)   -> block with its reason/filters, else allow
    d) guardrail call failed / timed out           -> allow (guardrail_error): fail-open, so a technical
                                                      error never blocks a real parent

    Logs decision, reason and filters, never the question text.
    """
    question = state.get("question", "").strip()

    if not question or len(question) > MAX_QUESTION_CHARS:
        return _decide(make_guard("block", "invalid_input"), status="blocked")

    if await is_emergency(question, state.get("history", [])):
        return _decide(make_guard("emergency", "emergency"))

    try:
        check = await apply_guardrail(question, "INPUT")
    except Exception as exc:
        log.warning("Input guardrail failed (%s); allowing the question (fail-open)", type(exc).__name__)
        return _decide(make_guard("allow", "guardrail_error"))

    if check.blocked:
        return _decide(make_guard("block", check.reason, check.filters), status="blocked")
    return _decide(make_guard("allow", "none", check.filters))


def _decide(guard: dict, status: str | None = None) -> ChatState:
    log.info(
        "guardrails: decision=%s reason=%s filters=%s", guard["decision"], guard["reason"], guard["filters"]
    )
    update: ChatState = {"guard": guard}
    if status:
        update["status"] = status  # type: ignore[typeddict-item]
    return update
