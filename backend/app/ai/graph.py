"""The Assistant graph.

    START -> guardrails --block------> refuse -> END
                        --emergency--> emergency -> END
                        --allow------> route -> retrieve -> answer -> output_check -> END

guardrails: our input checks + emergency detection (before the guardrail, so an emergency is never blocked)
+ the Bedrock guardrail on the question. output_check: the Bedrock guardrail on the answer.

No database or HTTP request is needed, so LangGraph Studio can load `graph` straight from this file.
"""

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.ai.nodes.answer import answer
from app.ai.nodes.emergency import emergency
from app.ai.nodes.guardrails import guardrails
from app.ai.nodes.output_check import output_check
from app.ai.nodes.refuse import refuse
from app.ai.nodes.retrieve import retrieve
from app.ai.nodes.route import route
from app.ai.state import ChatState


def _after_guardrails(state: ChatState) -> str:
    decision = (state.get("guard") or {}).get("decision", "allow")
    return {"block": "refuse", "emergency": "emergency"}.get(decision, "route")


def build_graph() -> CompiledStateGraph:
    builder = StateGraph(ChatState)
    builder.add_node("guardrails", guardrails)
    builder.add_node("refuse", refuse)
    builder.add_node("emergency", emergency)
    builder.add_node("route", route)
    builder.add_node("retrieve", retrieve)
    builder.add_node("answer", answer)
    builder.add_node("output_check", output_check)

    builder.add_edge(START, "guardrails")
    builder.add_conditional_edges("guardrails", _after_guardrails, ["refuse", "emergency", "route"])
    builder.add_edge("refuse", END)
    builder.add_edge("emergency", END)
    builder.add_edge("route", "retrieve")
    builder.add_edge("retrieve", "answer")
    builder.add_edge("answer", "output_check")
    builder.add_edge("output_check", END)
    return builder.compile()


graph = build_graph()
