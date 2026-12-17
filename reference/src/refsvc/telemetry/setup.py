"""Configure self-hosted OTLP telemetry, PII/secret scrubbing, and stdlib logging bridge."""

import logging
import re
import sys
from collections.abc import Sequence
from typing import TextIO

import logfire
from logfire.types import StringValue
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace import SpanProcessor
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Tracer

from refsvc.config import Settings

SCRUB_PATTERNS = (
    "api_key",
    "authorization",
    "bearer",
    "email",
    "password",
    "secret",
    "token",
)

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_BEARER_OR_KEY_RE = re.compile(r"(?:Bearer\s+\S+|sk-[A-Za-z0-9_-]{8,})")


class _RefsvcStderrHandler(logging.StreamHandler[TextIO]):
    """Scoped stderr handler for refsvc warnings and errors."""


def _scrub_string(value: StringValue) -> str:
    redacted = _EMAIL_RE.sub("[Scrubbed email]", value.value)
    return _BEARER_OR_KEY_RE.sub("[Scrubbed]", redacted)


def configure_telemetry(
    settings: Settings,
    *,
    additional_span_processors: Sequence[SpanProcessor] | None = None,
    scrubbing: bool = True,
) -> None:
    """Configure Logfire with send_to_logfire=False, non-blocking OTLP batching, and scrubbing."""
    processors: list[SpanProcessor] = (
        list(additional_span_processors) if additional_span_processors is not None else []
    )
    if settings.otlp_endpoint is not None and len(settings.otlp_endpoint) > 0:
        processors.append(
            BatchSpanProcessor(
                OTLPSpanExporter(endpoint=settings.otlp_endpoint),
                schedule_delay_millis=250,
            )
        )

    scrubbing_config: logfire.ScrubbingOptions | bool = (
        logfire.ScrubbingOptions(
            extra_patterns=list(SCRUB_PATTERNS),
            transform_string=_scrub_string,
        )
        if scrubbing
        else False
    )
    logfire.configure(
        service_name=settings.service_name,
        send_to_logfire=False,
        console=False,
        scrubbing=scrubbing_config,
        additional_span_processors=processors or None,
    )
    root_logger = logging.getLogger()
    if not any(isinstance(h, logfire.LogfireLoggingHandler) for h in root_logger.handlers):
        root_logger.addHandler(logfire.LogfireLoggingHandler())
    root_logger.setLevel(logging.INFO)

    app_logger = logging.getLogger("refsvc")
    if not any(isinstance(h, _RefsvcStderrHandler) for h in app_logger.handlers):
        stderr_handler = _RefsvcStderrHandler(sys.stderr)
        stderr_handler.setLevel(logging.WARNING)
        stderr_handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
        app_logger.addHandler(stderr_handler)


def flush_telemetry() -> None:
    """Flush batched OpenTelemetry spans before process shutdown."""
    logfire.force_flush()


def get_tracer(name: str) -> Tracer:
    """Return a vendor-neutral OpenTelemetry tracer."""
    return trace.get_tracer(name)


def get_logger(name: str) -> logging.Logger:
    """Return a named stdlib logger bridged to OpenTelemetry."""
    return logging.getLogger(name)
