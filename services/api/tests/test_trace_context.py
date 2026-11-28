"""Black-box acceptance checks for the patched trace-context dependency."""
import pytest
from opentelemetry import trace
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator


TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
SPAN_ID = "00f067aa0ba902b7"
TRACEPARENT = f"00-{TRACE_ID}-{SPAN_ID}-01"


def test_standard_remote_trace_context_round_trip():
    propagator = TraceContextTextMapPropagator()
    context = propagator.extract({"traceparent": TRACEPARENT})
    span = trace.get_current_span(context).get_span_context()
    assert span.is_valid and span.is_remote and span.trace_flags.sampled
    assert span.trace_id == int(TRACE_ID, 16) and span.span_id == int(SPAN_ID, 16)
    carrier = {}
    propagator.inject(carrier, context)
    assert carrier == {"traceparent": TRACEPARENT}


@pytest.mark.parametrize("size,valid", [(512, True), (513, False), (4096, False)])
def test_future_version_extensions_obey_traceparent_length_bound(size, valid):
    # Future-version extensions are valid input up to the security limit. This
    # checks public extraction behavior without timing assertions or regex hooks.
    prefix = f"01-{TRACE_ID}-{SPAN_ID}-01-"
    value = prefix + "a" * (size - len(prefix))
    context = TraceContextTextMapPropagator().extract({"traceparent": value})
    assert trace.get_current_span(context).get_span_context().is_valid is valid


@pytest.mark.parametrize("suffix", [" " * 128 + "\ninvalid", "\t" * 1024 + "\ninvalid"])
def test_whitespace_and_embedded_newline_carriers_are_rejected(suffix):
    # Bounded JSON-style carrier fixtures; no long-running exploit benchmark.
    context = TraceContextTextMapPropagator().extract({"traceparent": TRACEPARENT + suffix})
    assert not trace.get_current_span(context).get_span_context().is_valid
