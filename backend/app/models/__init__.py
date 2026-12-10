"""All models are imported here, so `import app.models` registers every table (Alembic needs it)."""

# The `documents` table lives in app/ingestion (it may become its own service). A plain module import (not
# `from ... import Document`), so importing app.ingestion.models first does not hit a circular import.
import app.ingestion.models  # noqa: F401
from app.models.base import Base
from app.models.chat import Conversation, Message
from app.models.memory import UserMemory
from app.models.review import MessageFeedback
from app.models.trace import Trace
from app.models.user import AccessToken, User

__all__ = ["AccessToken", "Base", "Conversation", "Message", "MessageFeedback", "Trace", "User", "UserMemory"]
