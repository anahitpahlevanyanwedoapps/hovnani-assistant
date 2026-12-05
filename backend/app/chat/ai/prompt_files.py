"""Prompt files in app/chat/ai/prompts/ and their versions.

Every prompt file starts with a version line, which is stripped before the text is used:

    <!-- version: v1 -->

Bump it whenever the prompt text changes, and log the change (with eval results before / after) in
docs/prompt-changes.md. Nodes report the version they used in the graph result (`prompt_versions`).
"""

import re
from functools import cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
UNVERSIONED = "unversioned"
_VERSION_LINE = re.compile(r"\A﻿?[ \t]*<!--\s*version:\s*([\w.\-]+)\s*-->[ \t]*\r?\n?")


def split_version(raw: str) -> tuple[str, str]:
    """(version, text without the version line). Files without the line are "unversioned"."""
    match = _VERSION_LINE.match(raw)
    if match is None:
        return UNVERSIONED, raw
    return match.group(1), raw[match.end() :]


@cache
def _read(name: str) -> tuple[str, str]:
    return split_version((PROMPTS_DIR / name).read_text(encoding="utf-8"))


def load_prompt(name: str) -> str:
    """The prompt text (version line removed), e.g. load_prompt("router.md")."""
    return _read(name)[1]


def prompt_version(name: str) -> str:
    return _read(name)[0]


def all_prompt_versions() -> dict[str, str]:
    """{file name: version} for every prompt file, sorted by name."""
    return {p.name: prompt_version(p.name) for p in sorted(PROMPTS_DIR.glob("*.md"))}
