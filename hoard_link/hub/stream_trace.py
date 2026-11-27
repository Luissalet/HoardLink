"""Trace correlation and the event sink used by the stream gateway."""

from dataclasses import dataclass, field
import logging
from time import monotonic, time
from uuid import uuid4

from .. import trace

HEADER = trace.HEADER
STREAM_OPERATION = "gateway.stream"
FIRST_FORWARD_OPERATION = "gateway.forward_first"
GATEWAY_LABELS = {
    STREAM_OPERATION: trace.LABELS["call"],
    FIRST_FORWARD_OPERATION: trace.LABELS["stage"],
}
log = logging.getLogger(__name__)


@dataclass
class GatewayTrace:
    incoming: str
    caller: str
    callee: str
    enabled: bool = True
    span_id: str = field(default_factory=lambda: uuid4().hex)
    started: float = field(default_factory=monotonic)
    started_at: float = field(default_factory=time)
    first_forward: tuple[float, float] | None = None
    outcome: str = "error"

    def __post_init__(self):
        self.trace_id, self.parent_id = trace.parse_header(self.incoming) or (uuid4().hex, None)

    @property
    def header(self):
        return f"{self.trace_id}/{self.span_id}"

    @property
    def headers(self):
        return {HEADER: self.header} if self.enabled else {}

    def forwarded(self, received):
        if self.first_forward is None:
            delay = monotonic() - received
            self.first_forward = (time() - delay, delay)

    def _record(self, operation, span_id, parent_id, start, elapsed, outcome):
        labels = GATEWAY_LABELS[operation]
        return {
            "version": trace.VERSION, "trace_id": self.trace_id, "span_id": span_id,
            "parent_id": parent_id, "caller": self.caller if trace.is_name(self.caller) else "unknown",
            "callee": self.callee if trace.is_name(self.callee) else "unknown",
            "operation": operation, "label_es": labels[0], "label_en": labels[1],
            "started_at": start, "duration_ms": round(elapsed * 1000, 3),
            "outcome": outcome, "detail": {},
        }

    def emit(self, events):
        if not self.enabled:
            return
        records = [self._record(STREAM_OPERATION, self.span_id, self.parent_id, self.started_at,
                                monotonic() - self.started, self.outcome)]
        if self.first_forward is not None:
            start, elapsed = self.first_forward
            records.append(self._record(FIRST_FORWARD_OPERATION, uuid4().hex, self.span_id, start, elapsed, "ok"))
        try:
            enqueue = getattr(events, "enqueue_trace_span", None)
            if enqueue is not None:
                for record in records:
                    enqueue(record)
                return
            sink = getattr(events, "emit_trace_spans", None)
            if sink is not None:
                sink(records, source="hub")
            else:  # Before the shared trace recorder is installed.
                for record in records:
                    log.debug("Stream gateway span %s", record)
        except Exception:  # Telemetry must not change the result of the HTTP request.
            log.warning("Could not record stream gateway spans")
