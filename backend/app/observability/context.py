"""The id of the request being handled, available anywhere in the same asyncio task (logs, traces)."""

import re
import uuid
from contextvars import ContextVar

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

# an incoming X-Request-ID is reused only when it looks like an id (no spaces, no text that could be
# anything a client wants to put in our logs)
_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


def new_request_id() -> str:
    return uuid.uuid4().hex


def clean_request_id(value: str | None) -> str:
    """The client's id if it is a safe token, else a new one."""
    return value if value and _VALID_ID.match(value) else new_request_id()


def get_request_id() -> str | None:
    return _request_id.get()


def set_request_id(value: str | None):
    """Returns a token for `reset_request_id`."""
    return _request_id.set(value)


def reset_request_id(token) -> None:
    _request_id.reset(token)
