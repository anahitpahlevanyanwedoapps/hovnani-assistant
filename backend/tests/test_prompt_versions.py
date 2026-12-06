"""Prompt files carry a version line; it is stripped before use and reported in the graph result."""

import pytest

from app.chat.ai.nodes import emergency as emergency_node
from app.chat.ai.nodes.answer import _system_prompt
from app.chat.ai.nodes.route import _system_prompt as router_prompt
from app.chat.ai.prompt_files import PROMPTS_DIR, UNVERSIONED, all_prompt_versions, load_prompt, split_version
from tests.conftest import run_graph


def test_every_prompt_file_has_a_version() -> None:
    versions = all_prompt_versions()
    assert set(versions) == {p.name for p in PROMPTS_DIR.glob("*.md")}
    assert UNVERSIONED not in versions.values()


@pytest.mark.parametrize(
    ("raw", "version", "text"),
    [
        ("<!-- version: v1 -->\nHello", "v1", "Hello"),
        ("<!-- version: v2.1 -->\r\nHello\r\n", "v2.1", "Hello\r\n"),
        ("﻿<!--version:v3-->\nHi", "v3", "Hi"),
        ("Hello\n<!-- version: v1 -->", UNVERSIONED, "Hello\n<!-- version: v1 -->"),
        ("No version", UNVERSIONED, "No version"),
    ],
)
def test_split_version(raw: str, version: str, text: str) -> None:
    assert split_version(raw) == (version, text)


@pytest.mark.parametrize("name", sorted(p.name for p in PROMPTS_DIR.glob("*.md")))
def test_version_line_never_reaches_a_model_or_user(name: str) -> None:
    assert "<!--" not in load_prompt(name)


def test_built_prompts_and_emergency_text_have_no_version_line() -> None:
    assert "<!--" not in _system_prompt("hy", None, True)
    assert "<!--" not in router_prompt()
    assert "<!--" not in emergency_node._message("hy")
    assert "<!--" not in emergency_node._message("en")


async def test_graph_reports_prompt_versions_per_node() -> None:
    _, final = await run_graph({"question": "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել", "language": "hy"})
    assert final["prompt_versions"] == {"guardrails": "v1", "route": "v2", "analyze": "v1", "answer": "v3"}

    _, final = await run_graph({"question": "Hello!", "language": "en"})
    assert final["prompt_versions"] == {"guardrails": "v1", "route": "v2", "converse": "v1"}

    _, final = await run_graph({"question": "My child is not breathing", "language": "en"})
    assert final["prompt_versions"] == {"guardrails": "v1", "emergency": "v2"}
    assert "<!--" not in final["answer"]
