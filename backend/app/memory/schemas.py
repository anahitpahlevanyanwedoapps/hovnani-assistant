from datetime import datetime

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class MemoryOut(BaseModel):
    """The remembered child's age as it is today. All null when nothing is remembered."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    # exact age in years, grown since it was given (e.g. 4.3); or a range chip ("3–6") with its group
    child_age: float | None = None
    age_group: str | None = None
    age_range: str | None = None
    saved_at: datetime | None = None
