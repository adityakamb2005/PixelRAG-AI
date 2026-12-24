"""Content-free JSON events for the dedicated worker process only."""
import json
import logging
import math
import sys
from typing import TextIO
from uuid import UUID


_JOB_STAGES = {"starting", "deleting", "building", "manifest", "verifying_index", "verifying_pages", "publishing"}
_MAINTENANCE_STAGES = {"recover_messages", "reconcile_uploads", "expire_requests"}
_EVENTS = {
    "job_completed": (_JOB_STAGES, None),
    "job_lease_lost": (_JOB_STAGES, None),
    "job_failed": (_JOB_STAGES, "PROCESSING_FAILED"),
    "maintenance_failed": (_MAINTENANCE_STAGES, "MAINTENANCE_FAILED"),
    "worker_database_retry": ({"runtime"}, "WORKER_DATABASE_RETRY"),
    "worker_failed": ({"runtime"}, "WORKER_FAILED"),
}
_LEVELS = {logging.DEBUG: "DEBUG", logging.INFO: "INFO", logging.WARNING: "WARNING",
           logging.ERROR: "ERROR", logging.CRITICAL: "CRITICAL"}


class WorkerJSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # Do not call getMessage(), formatException() or formatStack(): they can
        # interpolate document text, transport URLs, credentials or tracebacks.
        event = record.msg if type(record.msg) is str and record.msg in _EVENTS else "worker_event_rejected"
        result = {"event": event, "level": _LEVELS.get(record.levelno, "ERROR")}
        if event not in _EVENTS:
            return json.dumps(result, separators=(",", ":"))
        stages, safe_code = _EVENTS[event]
        fields = record.__dict__
        identity = fields.get("job_id")
        if event in {"job_completed", "job_lease_lost", "job_failed"}:
            if type(identity) is UUID:
                result["job_id"] = str(identity)
            elif type(identity) is str and len(identity) == 36:
                try:
                    if str(UUID(identity)) == identity:
                        result["job_id"] = identity
                except ValueError:
                    pass
        stage = fields.get("stage")
        if type(stage) is str and stage in stages:
            result["stage"] = stage
        code = fields.get("safe_code")
        if safe_code is not None and type(code) is str and code == safe_code:
            result["safe_code"] = safe_code
        duration = fields.get("duration_seconds")
        if type(duration) in (int, float):
            try:
                duration = float(duration)
            except OverflowError:
                duration = None
            if duration is not None and math.isfinite(duration) and duration >= 0:
                result["duration_seconds"] = duration
        return json.dumps(result, separators=(",", ":"), allow_nan=False)


class _WorkerHandler(logging.StreamHandler):
    def handleError(self, record: logging.LogRecord) -> None:
        # The default handler diagnostic prints the original message/arguments.
        # Even a broken output stream must never fall back to those raw fields.
        try:
            sys.stderr.write('{"event":"worker_logging_failed","level":"ERROR"}\n')
        except Exception:
            pass


def configure_worker_logging(stream: TextIO | None = None) -> None:
    logger = logging.getLogger("pixelrag_worker")
    for handler in tuple(logger.handlers):
        logger.removeHandler(handler)
        if isinstance(handler, _WorkerHandler):
            handler.close()
    handler = _WorkerHandler(sys.stdout if stream is None else stream)
    handler.setFormatter(WorkerJSONFormatter())
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.disabled = False
    logger.propagate = False
