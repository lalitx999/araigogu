"""Request ids, structured (JSON) logs and error tracking for ai-service.

The web app sends its request id in X-Request-ID (web/config/observability.py); it is attached to
every log line of the call and returned in the response, so a slow or failed chat can be followed from
the web request into the provider attempts here.
"""
import contextvars
import json
import logging
import re
import time
import uuid

import sentry_sdk
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")
_VALID_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")
REQUEST_ID_HEADER = "x-request-id"

access_log = logging.getLogger("ai-service.request")


def get_request_id() -> str:
    return _request_id.get()


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = _request_id.get() or "-"
        return True


_STANDARD = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime", "request_id",
                                                                           "color_message"}


class JsonFormatter(logging.Formatter):
    converter = time.gmtime

    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S") + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        for key, value in vars(record).items():
            if key not in _STANDARD and not key.startswith("_"):
                out[key] = value
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False, default=str)


def setup_logging(fmt: str, level: str = "INFO") -> None:
    """fmt: "json" or "text". Replaces the root handler; uvicorn's own loggers propagate into it."""
    handler = logging.StreamHandler()
    handler.addFilter(RequestIdFilter())
    handler.setFormatter(JsonFormatter() if fmt == "json" else
                         logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error"):  # one format for everything on stdout
        logging.getLogger(name).handlers = []
        logging.getLogger(name).propagate = True
    logging.getLogger("uvicorn.access").disabled = True  # replaced by the line RequestIdMiddleware writes
    for name in ("httpx", "httpx2"):  # the HTTP client logs every provider call at INFO
        logging.getLogger(name).setLevel(logging.WARNING)


class RequestIdMiddleware:
    """Plain ASGI middleware (not BaseHTTPMiddleware), so the context variable reaches the endpoint."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = dict(scope.get("headers") or []).get(REQUEST_ID_HEADER.encode(), b"").decode("latin-1")
        rid = incoming if _VALID_ID.match(incoming) else uuid.uuid4().hex
        token = _request_id.set(rid)
        sentry_sdk.set_tag("request_id", rid)
        started, status = time.monotonic(), 500

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", [])
                message["headers"] = [*message["headers"], (REQUEST_ID_HEADER.encode(), rid.encode())]
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            path = scope.get("path", "")
            if status >= 400 or path != "/health":  # the healthcheck runs every 15s
                access_log.log(logging.WARNING if status >= 500 else logging.INFO,
                               "%s %s %s", scope.get("method"), path, status,
                               extra={"method": scope.get("method"), "route": path, "status": status,
                                      "duration_ms": round((time.monotonic() - started) * 1000)})
            _request_id.reset(token)


def init_sentry(dsn: str, environment: str, release: str, traces_sample_rate: float) -> None:
    """Same rules as web: no request bodies (they hold the user's chat), no local variables, no PII."""
    if not dsn:
        return
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=release or None,
        traces_sample_rate=traces_sample_rate,
        send_default_pii=False,
        max_request_body_size="never",
        include_local_variables=False,
    )
    sentry_sdk.set_tag("service", "ai-service")
