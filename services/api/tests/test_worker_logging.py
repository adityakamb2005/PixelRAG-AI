"""Real handler/formatter checks; no infrastructure or telemetry service."""
import io
import json
import logging
import sys
from uuid import uuid4

import pytest

from pixelrag_api.worker_logging import configure_worker_logging
import pixelrag_api.worker as worker_module


@pytest.fixture
def worker_output():
    logger = logging.getLogger("pixelrag_worker")
    original = (list(logger.handlers), logger.level, logger.propagate, logger.disabled)
    output = io.StringIO()
    protected = [logging.getLogger(), logging.getLogger("httpx"), logging.getLogger("httpcore")]
    before = [(value.level, list(value.handlers), value.propagate, value.disabled) for value in protected]
    try:
        configure_worker_logging(output)
        assert [(value.level, list(value.handlers), value.propagate, value.disabled) for value in protected] == before
        yield logger, output
    finally:
        for handler in tuple(logger.handlers):
            logger.removeHandler(handler)
            handler.close()
        logger.handlers = original[0]
        logger.setLevel(original[1])
        logger.propagate, logger.disabled = original[2:]


@pytest.mark.parametrize("event,level,stage,code", [
    ("job_completed", logging.INFO, "publishing", None),
    ("job_failed", logging.WARNING, "verifying_pages", "PROCESSING_FAILED"),
    ("job_lease_lost", logging.WARNING, "building", None),
    ("maintenance_failed", logging.WARNING, "expire_requests", "MAINTENANCE_FAILED"),
    ("worker_database_retry", logging.WARNING, "runtime", "WORKER_DATABASE_RETRY"),
    ("worker_failed", logging.ERROR, "runtime", "WORKER_FAILED"),
])
def test_known_events_emit_safe_metadata(worker_output, event, level, stage, code):
    logger, output = worker_output
    identity = str(uuid4())
    logger.log(level, event, extra={"job_id": identity, "stage": stage, "safe_code": code,
                                   "duration_seconds": 0.25, "unused": "PRIVATE raw extra"})
    expected = {"event": event, "level": logging.getLevelName(level), "stage": stage, "duration_seconds": 0.25}
    if event.startswith("job_"): expected["job_id"] = identity
    if code is not None: expected["safe_code"] = code
    assert json.loads(output.getvalue()) == expected
    assert "PRIVATE" not in output.getvalue()


def test_raw_message_arguments_exception_stack_and_extra_values_never_reach_json(worker_output):
    logger, output = worker_output
    try:
        raise RuntimeError("PRIVATE exception text and credentials")
    except RuntimeError:
        # Feed hostile LogRecords through the real configured handler directly:
        # pytest's own capture handler is not the component under validation and
        # can itself reject intentionally invalid message-formatting arguments.
        handler = logger.handlers[0]
        record = logging.LogRecord(logger.name, logging.ERROR, __file__, 0, "job_failed",
                                   ("PRIVATE argument",), sys.exc_info(), sinfo="PRIVATE stack")
        record.__dict__.update(stage="building", safe_code="PROCESSING_FAILED",
                               request_url="PRIVATE signed URL", body="PRIVATE provider/document text")
        handler.handle(record)
        handler.handle(logging.LogRecord(logger.name, logging.ERROR, __file__, 0,
                                         "PRIVATE unknown message %s", ("PRIVATE interpolation",), sys.exc_info()))
    events = [json.loads(line) for line in output.getvalue().splitlines()]
    assert events == [
        {"event": "job_failed", "level": "ERROR", "stage": "building", "safe_code": "PROCESSING_FAILED"},
        {"event": "worker_event_rejected", "level": "ERROR"},
    ]
    assert "PRIVATE" not in output.getvalue() and "Traceback" not in output.getvalue()


@pytest.mark.parametrize("duration", [float("nan"), float("inf"), float("-inf"), -1, True, "PRIVATE duration", 10 ** 1000])
def test_invalid_duration_cannot_break_or_leak_through_logging(worker_output, duration):
    logger, output = worker_output
    logger.warning("job_failed", extra={"duration_seconds": duration, "stage": "PRIVATE stage",
                                        "safe_code": "PRIVATE code", "job_id": "PRIVATE identifier"})
    assert json.loads(output.getvalue()) == {"event": "job_failed", "level": "WARNING"}


@pytest.mark.parametrize("identity", ["PRIVATE identifier", "00000000-0000-4000-8000-00000000000A", "https://private.invalid/secret", 42])
def test_job_identifiers_must_be_canonical_uuids(worker_output, identity):
    logger, output = worker_output
    logger.warning("job_lease_lost", extra={"job_id": identity})
    assert json.loads(output.getvalue()) == {"event": "job_lease_lost", "level": "WARNING"}


def test_configuration_is_idempotent_and_does_not_change_root_or_http_logging(worker_output):
    logger, output = worker_output
    root = logging.getLogger()
    others = [logging.getLogger(name) for name in ("httpx", "httpcore")]
    original = [(log.level, list(log.handlers), log.propagate, log.disabled) for log in [root, *others]]
    configure_worker_logging(output)
    configure_worker_logging(output)
    assert len(logger.handlers) == 1 and logger.level == logging.INFO and logger.propagate is False
    assert [(log.level, list(log.handlers), log.propagate, log.disabled) for log in [root, *others]] == original
    logger.info("job_completed", extra={"duration_seconds": 1})
    assert len(output.getvalue().splitlines()) == 1


def test_broken_output_stream_uses_only_a_constant_safe_diagnostic(worker_output, monkeypatch):
    class Broken:
        def write(self, value):
            raise OSError("PRIVATE output failure")
    fallback = io.StringIO()
    monkeypatch.setattr(sys, "stderr", fallback)
    logger, _ = worker_output
    configure_worker_logging(Broken())
    logger.error("PRIVATE original message %s", "PRIVATE argument", stack_info=True)
    assert json.loads(fallback.getvalue()) == {"event": "worker_logging_failed", "level": "ERROR"}
    assert "PRIVATE" not in fallback.getvalue() and "Traceback" not in fallback.getvalue()


@pytest.mark.parametrize("outcome,expected", [("normal", 0), ("failure", 1), ("cancel", 130), ("interrupt", 130)])
def test_entrypoint_preserves_exit_semantics_without_raw_failure_tracebacks(worker_output, monkeypatch, outcome, expected):
    _, output = worker_output
    monkeypatch.setattr(sys, "stdout", output)
    def runner(coroutine):
        coroutine.close()  # No real event loop, credentials, pool or service.
        if outcome == "failure": raise RuntimeError("PRIVATE startup credentials and URL")
        if outcome == "cancel": raise worker_module.asyncio.CancelledError("PRIVATE cancellation")
        if outcome == "interrupt": raise KeyboardInterrupt("PRIVATE interrupt")
    monkeypatch.setattr(worker_module.asyncio, "run", runner)
    assert worker_module.main() == expected
    events = [json.loads(line) for line in output.getvalue().splitlines()]
    assert events == ([{"event": "worker_failed", "level": "ERROR", "stage": "runtime", "safe_code": "WORKER_FAILED"}]
                      if outcome == "failure" else [])
    assert "PRIVATE" not in output.getvalue() and "Traceback" not in output.getvalue()
