"""Every HTTP request gets an id: the client's X-Request-ID if it is a safe token, else a new one.

The id is set in the request context (logs and traces use it) and returned as the X-Request-ID header,
so a user or the frontend can quote it when something went wrong. A plain ASGI middleware (not
BaseHTTPMiddleware), so background tasks and streaming responses keep working.
"""

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.observability.context import clean_request_id, reset_request_id, set_request_id

HEADER = b"x-request-id"


class RequestIdMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = next((v.decode("latin-1") for k, v in scope.get("headers", []) if k == HEADER), None)
        request_id = clean_request_id(incoming)
        scope.setdefault("state", {})["request_id"] = request_id

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != HEADER]
                headers.append((HEADER, request_id.encode("latin-1")))
                message["headers"] = headers
            await send(message)

        token = set_request_id(request_id)
        try:
            await self.app(scope, receive, send_with_id)
        finally:
            reset_request_id(token)
