"""The Assistant graph.

    START -> guardrails --block------> refuse -> END
                        --emergency--> emergency -> END
                        --allow------> route --small_talk / about----------> converse -> output_check -> END
                                             --unclear----------------------> clarify  -> output_check -> END
                                             --off_topic / no collection----> off_topic -> END
                                             --forget_memory----------------> forget_memory -> END
                                             --question + collection--------> analyze
                analyze  --key fact missing (age-dependent, not asked yet)--> clarify_fact -> END
                         --otherwise--------------------------------------------> retrieve
                retrieve -> rerank --no passages*--> not_covered -> END
                                   --passages------> answer -> output_check -> END

    * with ALLOW_GENERAL_ANSWERS=true (development only) "no passages" goes to answer (general mode) instead.

guardrails: input checks, our emergency detection (before the guardrail, so an emergency is never blocked),
Bedrock guardrail on the question. route: intent + collection. Only a real question with a confident
collection reaches retrieve (Bedrock Knowledge Base, filtered by that collection, read-only). rerank:
reorders the candidates with a reranker model and keeps the best RERANK_TOP_N (pass-through with
RERANK_PROVIDER=none; on failure the vector order). answer: only
from the numbered passages, with [n] citations. converse / clarify: short LLM replies without the Knowledge
Base. analyze: text situation analysis of a question (age / grade, context, already tried, urgency,
search query) before the search. clarify_fact: asks ONCE for a missing child age / grade with quick
replies (rules in app/chat/ai/facts.py). output_check: Bedrock guardrail on every LLM-written reply + our
language / sources checks.

No database or HTTP request is needed, so LangGraph Studio can load `graph` straight from this file.
"""

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.chat.ai.nodes.analyze import analyze
from app.chat.ai.nodes.answer import answer
from app.chat.ai.nodes.clarify import clarify
from app.chat.ai.nodes.clarify_fact import clarify_fact, fact_to_ask
from app.chat.ai.nodes.converse import converse
from app.chat.ai.nodes.emergency import emergency
from app.chat.ai.nodes.forget_memory import forget_memory
from app.chat.ai.nodes.guardrails import guardrails
from app.chat.ai.nodes.not_covered import not_covered
from app.chat.ai.nodes.off_topic import off_topic
from app.chat.ai.nodes.output_check import output_check
from app.chat.ai.nodes.refuse import refuse
from app.chat.ai.nodes.rerank import rerank
from app.chat.ai.nodes.retrieve import retrieve
from app.chat.ai.nodes.route import route
from app.chat.ai.state import ChatState
from app.core.settings import get_settings

# nodes whose LLM output is streamed to the user
STREAMING_NODES = frozenset({"answer", "converse", "clarify"})


def _after_guardrails(state: ChatState) -> str:
    decision = (state.get("guard") or {}).get("decision", "allow")
    return {"block": "refuse", "emergency": "emergency"}.get(decision, "route")


def _after_route(state: ChatState) -> str:
    intent = (state.get("route") or {}).get("intent", "question")
    if intent in ("small_talk", "about"):
        return "converse"
    if intent == "unclear":
        return "clarify"
    if intent == "forget_memory":
        return "forget_memory"
    if intent == "question" and state.get("collection"):
        return "analyze"
    return "off_topic"  # off_topic, or a question without a confident collection


def _after_analyze(state: ChatState) -> str:
    return "clarify_fact" if fact_to_ask(state) else "retrieve"


def _after_rerank(state: ChatState) -> str:
    if state.get("passages") or get_settings().allow_general_answers:
        return "answer"
    return "not_covered"


def build_graph() -> CompiledStateGraph:
    builder = StateGraph(ChatState)
    builder.add_node("guardrails", guardrails)
    builder.add_node("refuse", refuse)
    builder.add_node("emergency", emergency)
    builder.add_node("route", route)
    builder.add_node("converse", converse)
    builder.add_node("clarify", clarify)
    builder.add_node("off_topic", off_topic)
    builder.add_node("forget_memory", forget_memory)
    builder.add_node("analyze", analyze)
    builder.add_node("clarify_fact", clarify_fact)
    builder.add_node("retrieve", retrieve)
    builder.add_node("rerank", rerank)
    builder.add_node("not_covered", not_covered)
    builder.add_node("answer", answer)
    builder.add_node("output_check", output_check)

    builder.add_edge(START, "guardrails")
    builder.add_conditional_edges("guardrails", _after_guardrails, ["refuse", "emergency", "route"])
    builder.add_edge("refuse", END)
    builder.add_edge("emergency", END)
    builder.add_conditional_edges(
        "route", _after_route, ["converse", "clarify", "off_topic", "forget_memory", "analyze"]
    )
    builder.add_conditional_edges("analyze", _after_analyze, ["clarify_fact", "retrieve"])
    builder.add_edge("clarify_fact", END)
    builder.add_edge("converse", "output_check")
    builder.add_edge("clarify", "output_check")
    builder.add_edge("off_topic", END)
    builder.add_edge("forget_memory", END)
    builder.add_edge("retrieve", "rerank")
    builder.add_conditional_edges("rerank", _after_rerank, ["answer", "not_covered"])
    builder.add_edge("not_covered", END)
    builder.add_edge("answer", "output_check")
    builder.add_edge("output_check", END)
    return builder.compile()


graph = build_graph()
