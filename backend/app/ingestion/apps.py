"""Content apps and their allowed categories, from apps.yaml, checked against the enabled collections."""

import logging
from functools import cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.knowledge.collections import enabled_collections

CONFIG_FILE = Path(__file__).resolve().parent / "apps.yaml"

logger = logging.getLogger(__name__)


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    categories: list[str] = Field(min_length=1)


class AppsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    apps: dict[str, AppConfig]


@cache
def load_apps() -> dict[str, frozenset[str]]:
    """{app: allowed categories}. Categories that are not enabled collections are dropped (and logged)."""
    data = yaml.safe_load(CONFIG_FILE.read_text(encoding="utf-8"))
    config = AppsConfig.model_validate(data)
    enabled = {c.slug for c in enabled_collections()}
    result: dict[str, frozenset[str]] = {}
    for app, app_config in config.apps.items():
        allowed = {c for c in app_config.categories if c in enabled}
        missing = sorted(set(app_config.categories) - allowed)
        if missing:
            logger.warning(
                "ingestion: app %s lists categories that are not enabled collections: %s "
                "(documents with them are rejected until they are added to collections.yaml)",
                app,
                ", ".join(missing),
            )
        result[app] = frozenset(allowed)
    return result


def known_apps() -> list[str]:
    return sorted(load_apps())


def allowed_categories(source_app: str) -> frozenset[str]:
    """Empty for an app that is not in apps.yaml."""
    return load_apps().get(source_app, frozenset())
