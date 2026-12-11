""""Health checks and request logging for the API.

Two kinds of health check, because they answer different questions:

    GET / health         "Is the process alive?" Never touches the database. A platform that
                        restarts containers on failure should use this one: restarting the API
                        does not fix a database outage.
    GET / health/ready   "Can it do its job right now?" Runs SELECT 1. Answers 503 when the
                        database cannot be reached, so a load balancer stops sending traffic
                        and the Compose start-up order waits for it.

Logging goes to standard output, one line per event, which is where Docker and every hosting
platform collect it. Set LOG_FORMAT = json(the Docker image does) for one JSON object per line
that a log service can search, or leave the default for readable text while developing.
LOG_LEVEL changes the level(default INFO).

Every request gets an id, returned in the X-Request-ID response header and written on every
log line produced while that request runs. A caller may send its own id, and it is only kept
if it is plain letters, digits and . _ - (so a caller cannot put newlines or markup in the log).
"""
import contextvars
import json
import logging
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware

from backend.database import get_db

HANDLER_NAME = "f1-stdout"
REQUEST_ID_HEADER = "X-Request-ID"

# Set for the duration of one request, so any log line written while handling it can say which one.
request_id_var = contextvars.ContextVar("request_id", default=None)

access_log = logging.getLogger("f1.access")
app_log = logging.getLogger("f1.app")

_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
# Probes run every few seconds. At INFO they would bury the real requests, so a successful
# probe is logged at DEBUG. A failing one is still logged at ERROR.
_PROBE_PATHS = frozenset({"/health", "/health/ready"})

# Every attribute a plain LogRecord has. Anything else on a record came from `extra=` and is
# written out as its own field.
_STANDARD_RECORD_FIELDS = frozenset(
    logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {
    "message", "asctime",
    # uvicorn attaches a copy of its messages with terminal colour codes in them. Not wanted in a log file.
    "color_message",
}


class JsonFormatter(logging.Formatter):
    """One JSON object per line: time, level, logger, message, request_id, extras, exception."""

    def format(self, record):
        entry = {
            "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        request_id = getattr(record, "request_id", None) or request_id_var.get()
        if request_id:
            entry["request_id"] = request_id
        for key, value in record.__dict__.items():
            if key not in _STANDARD_RECORD_FIELDS and key != "request_id" and not key.startswith("_"):
                entry[key] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        # default=str: a value that is not JSON (a date, a set) must never make logging itself fail.
        return json.dumps(entry, default=str)


class TextFormatter(logging.Formatter):
    """Readable lines for local development: time, level, logger, [request id] message."""

    def __init__(self):
        super().__init__("%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    def format(self, record):
        line = super().format(record)
        request_id = getattr(record, "request_id", None) or request_id_var.get()
        if request_id:
            head, sep, tail = line.partition(": ")
            line = f"{head} [{request_id}]{sep}{tail}"
        return line


def configure_logging():
    """Send all logging, including uvicorn's, to stdout in one format. Safe to call twice."""
    level = logging.getLevelName(os.getenv("LOG_LEVEL", "INFO").strip().upper())
    if not isinstance(level, int):  # getLevelName returns text like "Level LOUD" for an unknown name
        level = logging.INFO
    use_json = os.getenv("LOG_FORMAT", "text").strip().lower() == "json"

    handler = logging.StreamHandler(sys.stdout)
    handler.set_name(HANDLER_NAME)
    handler.setFormatter(JsonFormatter() if use_json else TextFormatter())

    root = logging.getLogger()
    for existing in list(root.handlers):
        if existing.get_name() == HANDLER_NAME:  # ours from an earlier call; replace, don't stack
            root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(level)

    # uvicorn installs its own handlers and format. Hand its logs to the root handler instead,
    # and drop its access log, because RequestLogMiddleware writes a better line per request.
    for name in ("uvicorn", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
    logging.getLogger("uvicorn.access").disabled = True
    # SQL statements are for debugging only. Raise this to INFO if you want to see them.
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)


class RequestLogMiddleware(BaseHTTPMiddleware):
    """Gives each request an id and writes one log line when it finishes."""

    async def dispatch(self, request: Request, call_next):
        sent = request.headers.get(REQUEST_ID_HEADER, "")
        request_id = sent if _VALID_REQUEST_ID.fullmatch(sent) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        try:
            try:
                response = await call_next(request)
            except Exception:
                # Logged here, once, with the traceback. The caller gets a plain 500 that says
                # nothing about the inside of the server.
                access_log.exception("Unhandled error in %s %s", request.method, request.url.path)
                response = JSONResponse({"detail": "Internal Server Error"}, status_code=500)

            duration_ms = round((time.perf_counter() - started) * 1000, 1)
            path, status = request.url.path, response.status_code
            if status >= 500:
                level = logging.ERROR
            elif path in _PROBE_PATHS:
                level = logging.DEBUG
            else:
                level = logging.INFO
            access_log.log(
                level, "%s %s %s %sms", request.method, path, status, duration_ms,
                extra={"method": request.method, "path": path, "status": status,
                       "duration_ms": duration_ms, "request_id": request_id},
            )
            response.headers[REQUEST_ID_HEADER] = request_id
            return response
        finally:
            request_id_var.reset(token)


health_router = APIRouter(tags=["health"])


@health_router.get("/health")
def liveness():
    """The process is up. Does not check the database."""
    return {"status": "ok"}


@health_router.get(
    "/health/ready",
    responses={503: {"description": "The database cannot be reached."}},
)
def readiness(db: Session = Depends(get_db)):
    """The API can reach its database."""
    try:
        db.execute(text("SELECT 1"))
    except Exception as err:
        # Name the kind of failure for whoever reads the log, but tell the caller nothing about
        # the database (host names, ports and messages stay out of the response).
        app_log.error("Readiness check failed: database unreachable (%s)", type(err).__name__)
        return JSONResponse({"status": "unavailable", "database": "error"}, status_code=503)
    return {"status": "ok", "database": "ok"}
