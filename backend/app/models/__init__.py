"""All models are imported here, so `import app.models` registers every table (Alembic needs it)."""

from app.models.base import Base
from app.models.user import AccessToken, User

__all__ = ["AccessToken", "Base", "User"]
