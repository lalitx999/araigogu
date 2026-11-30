"""Request ids, structured (JSON) logs and error tracking.

Every request gets an id: Caddy's (X-Request-ID, set per request in deploy/Caddyfile) or a fresh one.
It is attached to every log line written while handling the request, returned in the response header,
forwarded to ai-service (web/ai_client/client.py) and tagged on error reports, so one id finds the
whole story of a request across both services.
"""
import contextvars
import json
import logging
import re
import time
import uuid

import sentry_sdk

_request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")
_VALID_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")  # anything else from outside is replaced
REQUEST_ID_HEADER = "X-Request-ID"

access_log = logging.getLogger("web.request")


def get_request_id() -> str:
    return _request_id.get()


class OnlyExceptions(logging.Filter):
    """For django.request: keep its tracebacks, drop its "Service Unavailable: /x" lines for plain 4xx/5xx
    responses (the access log has them, and as ERROR records they would each become an error report)."""

    def filter(self, record: logging.LogRecord) -> bool:
        return record.exc_info is not None


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = _request_id.get() or "-"
        return True


# LogRecord attributes that are not extra fields
_STANDARD = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime", "request_id"}


class JsonFormatter(logging.Formatter):
    """One JSON object per line; fields passed with extra={...} are included as they are."""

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


JsonFormatter.converter = time.gmtime  # timestamps in UTC, matching the trailing Z


def logging_config(fmt: str, level: str = "INFO") -> dict:
    """fmt: "json" (production) or "text" (readable, for the dev console)."""
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "filters": {"request_id": {"()": RequestIdFilter}, "only_exceptions": {"()": OnlyExceptions}},
        "formatters": {
            "json": {"()": JsonFormatter},
            "text": {"format": "%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"},
        },
        "handlers": {
            "console": {"class": "logging.StreamHandler", "filters": ["request_id"],
                        "formatter": "json" if fmt == "json" else "text"},
        },
        "root": {"handlers": ["console"], "level": level},
        "loggers": {
            "django.request": {"filters": ["only_exceptions"]},
            "httpx": {"level": "WARNING"},  # one line per ai-service call; failures are logged by ai_client
        },
    }


class RequestIdMiddleware:
    """First in MIDDLEWARE: sets the request id and writes one access log line per request."""

    QUIET_PREFIXES = ("/static/", "/healthz")  # successful ones are not logged (healthcheck every 15s)

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        incoming = request.META.get("HTTP_X_REQUEST_ID", "")
        rid = incoming if _VALID_ID.match(incoming) else uuid.uuid4().hex
        token = _request_id.set(rid)
        request.request_id = rid
        sentry_sdk.set_tag("request_id", rid)
        started = time.monotonic()
        status = 500
        try:
            response = self.get_response(request)
            status = response.status_code
            response[REQUEST_ID_HEADER] = rid
            return response
        finally:
            if status >= 400 or not request.path.startswith(self.QUIET_PREFIXES):
                self._log(request, status, started)
            _request_id.reset(token)

    @staticmethod
    def _log(request, status: int, started: float) -> None:
        match = getattr(request, "resolver_match", None)
        # the URL pattern, not the raw path: paths such as accounts/verify/<uidb64>/<token>/ carry secrets
        route = "/" + match.route if match and match.route else request.path[:200]
        user = getattr(request, "user", None)
        # WARNING, not ERROR: the exception behind a 500 is already reported once by Sentry's Django integration
        level = logging.WARNING if status >= 500 else logging.INFO
        access_log.log(level, "%s %s %s", request.method, route, status, extra={
            "method": request.method,
            "route": route,
            "status": status,
            "duration_ms": round((time.monotonic() - started) * 1000),
            "user_id": user.pk if user is not None and user.is_authenticated else None,
        })


def init_sentry(dsn: str, environment: str, release: str, traces_sample_rate: float) -> None:
    """Error reports to Sentry or a self-hosted GlitchTip (same protocol). Nothing is sent without a DSN.

    Chat text, posts and passwords must not leave the server inside an error report, so request bodies
    and local variables are never attached, and no user details (IP, e-mail, cookies) are sent.
    """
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
    sentry_sdk.set_tag("service", "web")
