"""Vendor-neutral OpenTelemetry + self-hosted Logfire + stdlib logging bridge."""

from refsvc.telemetry.setup import configure_telemetry, flush_telemetry, get_logger, get_tracer

__all__ = ["configure_telemetry", "flush_telemetry", "get_logger", "get_tracer"]
