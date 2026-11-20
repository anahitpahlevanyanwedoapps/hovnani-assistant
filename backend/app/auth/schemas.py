import uuid
from datetime import datetime
from typing import Annotated

from fastapi_users import schemas
from pydantic import ConfigDict, EmailStr, StringConstraints
from pydantic.alias_generators import to_camel

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class UserRead(schemas.BaseUser[uuid.UUID]):
    """GET /api/users/me. JSON keys are camelCase (isActive, createdAt…) like the rest of the API."""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel, populate_by_name=True)

    name: str
    created_at: datetime


class UserCreate(schemas.CreateUpdateDictModel):
    """POST /api/auth/register. Deliberately NOT BaseUserCreate: no is_active / is_superuser / is_verified,
    so clients can't even send them (unknown fields are ignored)."""

    email: EmailStr
    password: str
    name: Name
