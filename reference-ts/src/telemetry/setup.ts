/**
 * Generic OpenTelemetry NodeSDK setup with non-blocking BatchSpanProcessor and scrubbed JSON logs.
 */

import { trace } from "@opentelemetry/api";
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-proto";
import { resourceFromAttributes } from "@opentelemetry/resources";
import { NodeSDK } from "@opentelemetry/sdk-node";
import { BatchSpanProcessor, type SpanExporter } from "@opentelemetry/sdk-trace";
import { ATTR_SERVICE_NAME } from "@opentelemetry/semantic-conventions";
import { ScrubbingSpanExporter, scrubLogPayload } from "./scrubbing.ts";

export interface TelemetryRuntime {
  readonly flush: () => Promise<void>;
  readonly shutdown: () => Promise<void>;
}

export interface TelemetryConfig {
  readonly serviceName: string;
  readonly otlpEndpoint?: string;
  readonly scrubEnabled: boolean;
  readonly customExporter?: SpanExporter;
}

/**
 * Emit a single-line structured JSON log enriched with active OTel trace/span IDs.
 */
export function logStructured(
  level: "info" | "warn" | "error",
  event: string,
  fields: Readonly<Record<string, unknown>>,
  options: { readonly scrub?: boolean; readonly sink?: (line: string) => void } = {},
): string {
  const activeSpan = trace.getActiveSpan();
  const spanCtx = activeSpan?.spanContext();
  const rawPayload = {
    level,
    event,
    ...(spanCtx !== undefined ? { traceId: spanCtx.traceId, spanId: spanCtx.spanId } : {}),
    ...fields,
  };
  const finalPayload = options.scrub === false ? rawPayload : scrubLogPayload(rawPayload);
  const line = JSON.stringify(finalPayload);
  const sink = options.sink ?? ((text: string) => process.stdout.write(`${text}\n`));
  sink(line);
  return line;
}

/**
 * Start OpenTelemetry NodeSDK using BatchSpanProcessor({ exporter }) with explicit flush/shutdown.
 */
export function startTelemetry(config: TelemetryConfig): TelemetryRuntime {
  const rawExporter: SpanExporter | null =
    config.customExporter ??
    (config.otlpEndpoint !== undefined
      ? new OTLPTraceExporter({ url: config.otlpEndpoint })
      : null);

  if (rawExporter === null) {
    return {
      flush: async () => Promise.resolve(),
      shutdown: async () => Promise.resolve(),
    };
  }

  const scrubbedExporter = new ScrubbingSpanExporter(rawExporter, config.scrubEnabled);
  const batchProcessor = new BatchSpanProcessor({ exporter: scrubbedExporter });
  const sdk = new NodeSDK({
    resource: resourceFromAttributes({ [ATTR_SERVICE_NAME]: config.serviceName }),
    spanProcessors: [batchProcessor],
  });
  sdk.start();

  return {
    flush: async () => {
      await batchProcessor.forceFlush();
    },
    shutdown: async () => {
      await batchProcessor.forceFlush();
      await sdk.shutdown();
    },
  };
}
