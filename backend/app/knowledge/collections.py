"""Knowledge collections from collections.yaml, loaded once and validated with pydantic."""

from functools import cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator

CONFIG_FILE = Path(__file__).resolve().parent / "collections.yaml"

SpecialistKind = Literal["family", "medical", "priest"]
# facts the assistant may ask for (app/chat/ai/facts.py knows how to ask and what counts as "given")
RequiredFact = Literal["child_age", "grade"]


class Collection(BaseModel):
    slug: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name_hy: str
    name_en: str
    description: str
    examples: list[str] = Field(min_length=1)
    answer_rules: list[str] = []
    specialist_kind: SpecialistKind | None = None
    required_facts: list[RequiredFact] = []
    enabled: bool = True

    @field_validator("required_facts")
    @classmethod
    def _no_duplicate_facts(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError(f"duplicate required_facts: {value}")
        return value

    def name(self, language: str) -> str:
        return self.name_en if language == "en" else self.name_hy


class CollectionsConfig(BaseModel):
    collections: list[Collection]

    @field_validator("collections")
    @classmethod
    def _unique_slugs(cls, value: list[Collection]) -> list[Collection]:
        slugs = [c.slug for c in value]
        if len(slugs) != len(set(slugs)):
            raise ValueError(f"duplicate collection slugs in {CONFIG_FILE.name}: {slugs}")
        if "none" in slugs:
            raise ValueError('"none" is reserved (the router uses it for "no collection")')
        return value


@cache
def load_collections() -> tuple[Collection, ...]:
    """All collections (enabled or not), in file order. Raises on an invalid file."""
    data = yaml.safe_load(CONFIG_FILE.read_text(encoding="utf-8"))
    return tuple(CollectionsConfig.model_validate(data).collections)


def enabled_collections() -> tuple[Collection, ...]:
    return tuple(c for c in load_collections() if c.enabled)


def topics_text(language: str) -> str:
    """Enabled collection names as one phrase: "ծնողություն և դպրոց" / "parenting and school"."""
    names = [c.name(language).lower() for c in enabled_collections()]
    joiner = " and " if language == "en" else " և "
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + joiner + names[-1]


def get_collection(slug: str | None) -> Collection | None:
    """The enabled collection with this slug, or None."""
    return next((c for c in enabled_collections() if c.slug == slug), None)
