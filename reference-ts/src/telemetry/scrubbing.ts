/**
 * Centralized immutable PII/secret scrubbing shared by OpenTelemetry span export and JSON logs.
 */

import type { Attributes } from "@opentelemetry/api";
import type { ReadableSpan, SpanExporter, TimedEvent } from "@opentelemetry/sdk-trace";

type ExportCallback = Parameters<SpanExporter["export"]>[1];

const SENSITIVE_KEY_RE =
  /(?:api[_-]?key|authorization|bearer|password|passwd|secret|token|cookie|email|ssn|credit[_-]?card)/i;

const VALUE_PATTERNS: readonly [RegExp, string][] = [
  [/Bearer\s+[A-Za-z0-9._~+/=-]{6,}/gi, "[Scrubbed:bearer]"],
  [/\bsk-[A-Za-z0-9_-]{8,}\b/g, "[Scrubbed:api-key]"],
  [/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g, "[Scrubbed:email]"],
];

function scrubText(value: string): string {
  let out = value;
  for (const [pattern, replacement] of VALUE_PATTERNS) {
    out = out.replace(pattern, replacement);
  }
  return out;
}

function scrubNestedAnyValue(value: unknown, keyHint = ""): unknown {
  if (keyHint.length > 0 && SENSITIVE_KEY_RE.test(keyHint)) {
    return "[Scrubbed:sensitive-key]";
  }
  if (value === undefined || value === null) {
    return value;
  }
  if (typeof value === "string") {
    return scrubText(value);
  }
  if (value instanceof Uint8Array) {
    return new Uint8Array(value);
  }
  if (Array.isArray(value)) {
    return value.map((item) => scrubNestedAnyValue(item));
  }
  if (typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value)) {
      out[k] = scrubNestedAnyValue(v, k);
    }
    return out;
  }
  return value;
}

function scrubAttributes(attrs: Attributes): Attributes {
  const out: Attributes = {};
  for (const [key, val] of Object.entries(attrs)) {
    const cleaned = scrubNestedAnyValue(val, key);
    if (cleaned !== undefined) {
      out[key] = cleaned;
    }
  }
  return out;
}

/**
 * Recursively scrub structured log payload objects, maps, arrays, and strings (preserving Uint8Array).
 */
export function scrubLogPayload(value: unknown, keyHint = ""): unknown {
  return scrubNestedAnyValue(value, keyHint);
}

function scrubTimedEvent(event: TimedEvent): TimedEvent {
  return {
    name: scrubText(event.name),
    time: event.time,
    ...(event.attributes !== undefined ? { attributes: scrubAttributes(event.attributes) } : {}),
    ...(event.droppedAttributesCount !== undefined
      ? { droppedAttributesCount: event.droppedAttributesCount }
      : {}),
  };
}

/**
 * Project a sanitized immutable ReadableSpan copy across name, attributes, events, links, status, and resource.
 */
export function projectScrubbedSpan(span: ReadableSpan): ReadableSpan {
  const scrubbedAttributes = scrubAttributes(span.attributes);
  const scrubbedEvents = span.events.map((event) => scrubTimedEvent(event));
  const scrubbedLinks = span.links.map((link) => ({
    ...link,
    ...(link.attributes !== undefined ? { attributes: scrubAttributes(link.attributes) } : {}),
  }));
  const scrubbedStatus =
    span.status.message !== undefined
      ? { code: span.status.code, message: scrubText(span.status.message) }
      : span.status;
  const scrubbedResourceAttrs = scrubAttributes(span.resource.attributes);
  const scrubbedResource = {
    ...span.resource,
    attributes: scrubbedResourceAttrs,
    merge: span.resource.merge.bind(span.resource),
    getRawAttributes: () => Object.entries(scrubbedResourceAttrs),
  };

  return {
    name: scrubText(span.name),
    kind: span.kind,
    spanContext: () => span.spanContext(),
    ...(span.parentSpanContext !== undefined ? { parentSpanContext: span.parentSpanContext } : {}),
    startTime: span.startTime,
    endTime: span.endTime,
    status: scrubbedStatus,
    attributes: scrubbedAttributes,
    links: scrubbedLinks,
    events: scrubbedEvents,
    duration: span.duration,
    ended: span.ended,
    resource: scrubbedResource,
    instrumentationScope: span.instrumentationScope,
    droppedAttributesCount: span.droppedAttributesCount,
    droppedEventsCount: span.droppedEventsCount,
    droppedLinksCount: span.droppedLinksCount,
  };
}

/**
 * SpanExporter wrapper that projects sanitized immutable copies before delegating to the inner exporter.
 */
export class ScrubbingSpanExporter implements SpanExporter {
  private readonly inner: SpanExporter;
  private readonly enabled: boolean;

  constructor(inner: SpanExporter, enabled = true) {
    this.inner = inner;
    this.enabled = enabled;
  }

  public export(spans: ReadableSpan[], resultCallback: ExportCallback): void {
    const outgoing = this.enabled ? spans.map((span) => projectScrubbedSpan(span)) : spans;
    this.inner.export(outgoing, resultCallback);
  }

  public async shutdown(): Promise<void> {
    await this.inner.shutdown();
  }

  public async forceFlush(): Promise<void> {
    if (this.inner.forceFlush !== undefined) {
      await this.inner.forceFlush();
    }
  }
}
