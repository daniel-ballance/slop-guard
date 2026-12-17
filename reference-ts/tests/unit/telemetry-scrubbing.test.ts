import { SpanStatusCode, trace } from "@opentelemetry/api";
import { InMemorySpanExporter, type ReadableSpan } from "@opentelemetry/sdk-trace";
import { describe, expect, it } from "vitest";
import {
  projectScrubbedSpan,
  ScrubbingSpanExporter,
  scrubLogPayload,
} from "../../src/telemetry/scrubbing.ts";
import { logStructured, startTelemetry } from "../../src/telemetry/setup.ts";

function serializeSpan(s: ReadableSpan): string {
  return JSON.stringify({
    name: s.name,
    attrs: s.attributes,
    events: s.events,
    links: s.links,
    status: s.status,
    resource: s.resource.attributes,
  });
}

describe("positive-control telemetry and log scrubbing across all OTel surfaces", () => {
  it("redacts nested AnyValue objects/arrays, resources, links, events, status, and logs while preserving Uint8Array and benign markers", async () => {
    const canarySecret = "sk-live-canary99999999";
    const canaryBearer = "Bearer superSecretToken98765";
    const canaryEmail = "canary.user@example.com";
    const nestedEmail = "nested.map@example.com";
    const arrayObjEmail = "array.item@example.com";
    const resourceEmail = "resource.owner@example.com";
    const linkEmail = "link.peer@example.com";
    const benignMarker = "telemetry-benign-marker-ok";
    const rawBytes = new Uint8Array([1, 2, 3, 4]);

    const unscrubbedSink = new InMemorySpanExporter();
    const unscrubbedRuntime = startTelemetry({
      serviceName: `refsvc-raw-${resourceEmail}`,
      scrubEnabled: false,
      customExporter: unscrubbedSink,
    });

    const tracer = trace.getTracer("scrub-test");
    tracer.startActiveSpan(
      `dispatch ${canaryEmail}`,
      {
        links: [
          {
            context: {
              traceId: "12345678901234567890123456789012",
              spanId: "1234567890123456",
              traceFlags: 1,
            },
            attributes: {
              "peer.note": `linked ${linkEmail}`,
              "peer.meta": { email: linkEmail, ok: benignMarker },
            },
          },
        ],
      },
      (span) => {
        span.setAttributes({
          "customer.email": canaryEmail,
          "auth.header": canaryBearer,
          "safe.note": `token=${canarySecret} user=${canaryEmail}`,
          "safe.tags": [benignMarker, `leak:${canarySecret}`],
          "nested.obj": { email: nestedEmail, note: `secret ${canarySecret}` },
          "nested.arr": [{ value: arrayObjEmail, token: canarySecret }],
          "binary.payload": rawBytes,
          "telemetry.marker": benignMarker,
        });
        span.addEvent(`failed for ${canaryEmail}`, {
          "exception.message": `auth rejected ${canaryBearer} ${canarySecret}`,
          "event.nested": { contact: nestedEmail },
        });
        span.setStatus({ code: SpanStatusCode.ERROR, message: `bad key ${canarySecret}` });
        span.end();
      },
    );
    await unscrubbedRuntime.flush();

    const rawSpans = unscrubbedSink.getFinishedSpans();
    expect(rawSpans.length).toBeGreaterThanOrEqual(1);
    const allCanaries = [
      canarySecret,
      canaryBearer,
      canaryEmail,
      nestedEmail,
      arrayObjEmail,
      resourceEmail,
      linkEmail,
    ];

    const rawDump = rawSpans.map(serializeSpan).join("\n");
    for (const secret of allCanaries) {
      expect(rawDump).toContain(secret);
    }

    const scrubbedSpans = rawSpans.map((span) => projectScrubbedSpan(span));
    const scrubbedDump = scrubbedSpans.map(serializeSpan).join("\n");
    expect(scrubbedDump).toContain(benignMarker);
    expect(scrubbedDump).toContain("[Scrubbed:");
    for (const secret of allCanaries) {
      expect(scrubbedDump).not.toContain(secret);
    }
    const preservedBytes = scrubbedSpans[0]?.attributes["binary.payload"];
    expect(preservedBytes).toEqual(new Uint8Array([1, 2, 3, 4]));
    expect(scrubbedSpans[0]?.resource.getRawAttributes().length).toBeGreaterThan(0);

    const wrappedSink = new InMemorySpanExporter();
    const wrapper = new ScrubbingSpanExporter(wrappedSink, true);
    await new Promise<void>((resolve) => {
      wrapper.export(rawSpans, () => {
        resolve();
      });
    });
    const exportedDump = wrappedSink.getFinishedSpans().map(serializeSpan).join("\n");
    for (const secret of allCanaries) {
      expect(exportedDump).not.toContain(secret);
    }
    expect(exportedDump).toContain(benignMarker);
    await wrapper.forceFlush();
    await wrapper.shutdown();
    await unscrubbedRuntime.shutdown();

    const rawLogLines: string[] = [];
    logStructured(
      "info",
      "canary",
      {
        authorization: canaryBearer,
        note: `email ${canaryEmail} key ${canarySecret}`,
        marker: benignMarker,
      },
      { scrub: false, sink: (line) => rawLogLines.push(line) },
    );
    expect(rawLogLines[0]).toContain(canarySecret);

    const scrubbedLogLines: string[] = [];
    logStructured(
      "info",
      "canary",
      {
        authorization: canaryBearer,
        nested: [{ note: `email ${canaryEmail} key ${canarySecret}` }],
        marker: benignMarker,
      },
      { scrub: true, sink: (line) => scrubbedLogLines.push(line) },
    );
    expect(scrubbedLogLines[0]).toContain(benignMarker);
    expect(scrubbedLogLines[0]).toContain("[Scrubbed:");
    expect(scrubbedLogLines[0]).not.toContain(canarySecret);
    expect(scrubbedLogLines[0]).not.toContain(canaryEmail);
    expect(scrubLogPayload({ secretToken: "abc", empty: null })).toEqual({
      secretToken: "[Scrubbed:sensitive-key]",
      empty: null,
    });
  });
});
