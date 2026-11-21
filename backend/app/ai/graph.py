"""The Assistant graph.

    START -> guardrails --block------> refuse -> END
                        --emergency--> emergency -> END
                        --allow------> route --no collection--> not_covered -> END
                                             --collection---> retrieve --no passages*--> not_covered -> END
                                                                       --passages----> answer -> output_check
                                                                                                 -> END

    * with ALLOW_GENERAL_ANSWERS=true (development only) "no passages" goes to answer (general mode) instead.

guardrails: input checks, our emergency detection (before the guardrail, so an emergency is never blocked),
Bedrock guardrail on the question. route: picks the collection. retrieve: Bedrock Knowledge Base, filtered
by that collection (read-only). answer: only from the numbered passages, with [n] citations.
output_check: Bedrock guardrail on the answer + our language / sources checks.

No database or HTTP request is needed, so LangGraph Studio can load `graph` straight from this file.
"""

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.ai.nodes.answer import answer
from app.ai.nodes.emergency import emergency
from app.ai.nodes.guardrails import guardrails
from app.ai.nodes.not_covered import not_covered
from app.ai.nodes.output_check import output_check
from app.ai.nodes.refuse import refuse
from app.ai.nodes.retrieve import retrieve
from app.ai.nodes.route import route
from app.ai.state import ChatState
from app.core.settings import get_settings


def _after_guardrails(state: ChatState) -> str:
    decision = (state.get("guard") or {}).get("decision", "allow")
    return {"block": "refuse", "emergency": "emergency"}.get(decision, "route")


def _after_route(state: ChatState) -> str:
    return "retrieve" if state.get("collection") else "not_covered"


def _after_retrieve(state: ChatState) -> str:
    if state.get("passages") or get_settings().allow_general_answers:
        return "answer"
    return "not_covered"


def build_graph() -> CompiledStateGraph:
    builder = StateGraph(ChatState)
    builder.add_node("guardrails", guardrails)
    builder.add_node("refuse", refuse)
    builder.add_node("emergency", emergency)
    builder.add_node("route", route)
    builder.add_node("retrieve", retrieve)
    builder.add_node("not_covered", not_covered)
    builder.add_node("answer", answer)
    builder.add_node("output_check", output_check)

    builder.add_edge(START, "guardrails")
    builder.add_conditional_edges("guardrails", _after_guardrails, ["refuse", "emergency", "route"])
    builder.add_edge("refuse", END)
    builder.add_edge("emergency", END)
    builder.add_conditional_edges("route", _after_route, ["retrieve", "not_covered"])
    builder.add_conditional_edges("retrieve", _after_retrieve, ["answer", "not_covered"])
    builder.add_edge("not_covered", END)
    builder.add_edge("answer", "output_check")
    builder.add_edge("output_check", END)
    return builder.compile()


graph = build_graph()
