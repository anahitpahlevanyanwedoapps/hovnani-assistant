"""Try the graph from the terminal:

uv run python -m app.ai.run "Ինչպե՞ս օգնել երեխային քնել"
uv run python -m app.ai.run "How do I help my child sleep?" --lang en

Streams the answer, then prints a summary: status, guard, route, passages (title / page / score, not the
full text), citations, referral, review flags and the prompt version each node used.
"""

import argparse
import asyncio
import json
import sys

from app.ai.graph import STREAMING_NODES, graph


def summary(final: dict) -> dict:
    return {
        "status": final.get("status"),
        "guard": final.get("guard"),
        "route": final.get("route"),
        "collection": final.get("collection"),
        "passages": [
            {
                "n": i,
                "title": p.get("source_title"),
                "page": p.get("page"),
                "score": round(p.get("score", 0), 3),
            }
            for i, p in enumerate(final.get("passages") or [], start=1)
        ],
        "citations": final.get("citations"),
        "referral": final.get("referral"),
        "review_flags": final.get("review_flags") or [],
        "prompt_versions": final.get("prompt_versions") or {},
    }


async def main(question: str, language: str) -> None:
    final: dict = {}
    streamed = False
    async for mode, chunk in graph.astream(
        {"question": question, "language": language, "history": []},
        stream_mode=["messages", "values"],
    ):
        if mode == "messages":
            message, metadata = chunk
            if metadata.get("langgraph_node") in STREAMING_NODES and message.text:
                print(message.text, end="", flush=True)
                streamed = True
        else:
            final = chunk

    # not streamed: refusals / emergency / not_covered texts (not from the LLM). If the answer was changed
    # after streaming (unknown [n] markers removed, guardrail fallback), the final text is printed too.
    if final.get("answer") and (not streamed or final.get("status") == "refused"):
        print(("\n\n--- final answer ---\n" if streamed else "") + final["answer"], end="")
    print("\n\n--- result ---")
    print(json.dumps(summary(final), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Armenian text on the Windows console
    parser = argparse.ArgumentParser(description="Run the Hovnani Assistant graph once.")
    parser.add_argument("question")
    parser.add_argument("--lang", choices=["hy", "en"], default="hy")
    args = parser.parse_args()
    asyncio.run(main(args.question, args.lang))
