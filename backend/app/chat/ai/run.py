"""Try the graph from the terminal:

uv run python -m app.chat.ai.run "Ինչպե՞ս օգնել երեխային քնել"
uv run python -m app.chat.ai.run "How do I help my child sleep?" --lang en
uv run python -m app.chat.ai.run "Ինչպե՞ս օգնել երեխային քնել" --reply "1–3"

Streams the answer, then prints a summary: status, guard, route, analysis, asked fact / quick replies,
confidence, passages (title / page / score, not the full text), the rerank order before / after (title,
page, vector score, rerank score) when reranking ran, citations, referral, review flags and the prompt
version each node used. --reply sends a second message in the same conversation (e.g. a quick
reply to the assistant's age question), with the first turn as history.
"""

import argparse
import asyncio
import json
import sys

from app.chat.ai.confidence import compute_confidence
from app.chat.ai.graph import STREAMING_NODES, graph


def summary(final: dict) -> dict:
    return {
        "status": final.get("status"),
        "guard": final.get("guard"),
        "route": final.get("route"),
        "collection": final.get("collection"),
        "question": final.get("question"),
        "analysis": final.get("analysis"),
        "asked_fact": final.get("asked_fact"),
        "quick_replies": final.get("quick_replies"),
        "passages": [
            {
                "n": i,
                "title": p.get("source_title"),
                "page": p.get("page"),
                "score": round(p.get("score", 0), 3),
                **({"rerank_score": p["rerank_score"]} if p.get("rerank_score") is not None else {}),
            }
            for i, p in enumerate(final.get("passages") or [], start=1)
        ],
        "rerank": _rerank_summary(final.get("rerank")),
        "citations": final.get("citations"),
        "confidence": compute_confidence(final),
        "referral": final.get("referral"),
        "review_flags": final.get("review_flags") or [],
        "prompt_versions": final.get("prompt_versions") or {},
    }


def _rerank_summary(info: dict | None) -> dict | None:
    if not info:
        return None
    return {k: v for k, v in info.items() if k not in ("before", "after")}


def print_rerank_order(info: dict | None) -> None:
    """The candidate order before (vector) and after reranking."""
    if not info:
        return
    for label in ("before", "after"):
        print(f"\n--- rerank: {label} ({len(info[label])}) ---")
        for i, p in enumerate(info[label], start=1):
            rerank = "-" if p["rerank_score"] is None else f"{p['rerank_score']:.3f}"
            print(f"{i:>2}. {p['title']} p.{p['page']}  vector={p['vector_score']:.3f}  rerank={rerank}")


async def run_once(question: str, language: str, history: list[dict]) -> dict:
    final: dict = {}
    streamed = False
    async for mode, chunk in graph.astream(
        {"question": question, "language": language, "history": history},
        stream_mode=["messages", "values"],
    ):
        if mode == "messages":
            message, metadata = chunk
            if metadata.get("langgraph_node") in STREAMING_NODES and message.text:
                print(message.text, end="", flush=True)
                streamed = True
        else:
            final = chunk

    # not streamed: refusals / emergency / not_covered / fact questions (not from the LLM). If the answer
    # was changed after streaming (unknown [n] markers removed, guardrail fallback), the final text is
    # printed too.
    if final.get("answer") and (not streamed or final.get("status") == "refused"):
        print(("\n\n--- final answer ---\n" if streamed else "") + final["answer"], end="")
    print_rerank_order(final.get("rerank"))
    print("\n\n--- result ---")
    print(json.dumps(summary(final), ensure_ascii=False, indent=2))
    return final


async def main(question: str, language: str, reply: str | None) -> None:
    first = await run_once(question, language, [])
    if reply is None:
        return
    assistant = {"role": "assistant", "content": first.get("answer", "")}
    if first.get("asked_fact"):
        assistant["asked_fact"] = first["asked_fact"]
    print(f"\n=== reply: {reply} ===\n")
    await run_once(reply, language, [{"role": "user", "content": question}, assistant])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Armenian text on the Windows console
    parser = argparse.ArgumentParser(
        description="Run the Hovnani Assistant graph once (or twice with --reply)."
    )
    parser.add_argument("question")
    parser.add_argument("--lang", choices=["hy", "en"], default="hy")
    parser.add_argument("--reply", help="a second message in the same conversation, e.g. 1–3")
    args = parser.parse_args()
    asyncio.run(main(args.question, args.lang, args.reply))
