"""Try the graph from the terminal:

uv run python -m app.ai.run "Ինչպե՞ս օգնել երեխային քնել"
uv run python -m app.ai.run "How do I help my child sleep?" --lang en
"""

import argparse
import asyncio
import json
import sys

from app.ai.graph import graph


async def main(question: str, language: str) -> None:
    final: dict = {}
    streamed = False
    async for mode, chunk in graph.astream(
        {"question": question, "language": language, "history": []},
        stream_mode=["messages", "values"],
    ):
        if mode == "messages":
            message, metadata = chunk
            if metadata.get("langgraph_node") == "answer" and message.text:
                print(message.text, end="", flush=True)
                streamed = True
        else:
            final = chunk

    if not streamed and final.get("answer"):  # e.g. a refusal: not produced by the LLM, so not streamed
        print(final["answer"], end="")
    print("\n\n--- final state ---")
    print(json.dumps(final, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Armenian text on the Windows console
    parser = argparse.ArgumentParser(description="Run the Hovnani Assistant graph once.")
    parser.add_argument("question")
    parser.add_argument("--lang", choices=["hy", "en"], default="hy")
    args = parser.parse_args()
    asyncio.run(main(args.question, args.lang))
