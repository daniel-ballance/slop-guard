/**
 * Sole owner of process.env: validates all runtime configuration at startup via strict Zod schema.
 */

import { z } from "zod";

const SettingsSchema = z.strictObject({
  port: z.coerce.number().int().min(0).max(65535).default(8787),
  host: z.string().min(1).default("127.0.0.1"),
  dbPath: z.string().min(1).default("./refsvc.db"),
  migrationsDir: z.string().min(1).default("./migrations"),
  uiDistDir: z.string().min(1).default("./dist/ui"),
  fulfillmentBaseUrl: z.string().url().optional(),
  fulfillmentTimeoutMs: z.coerce.number().int().min(100).max(30000).default(2500),
  otlpEndpoint: z.string().url().optional(),
  serviceName: z.string().min(1).default("refsvc-ts"),
  scrubTelemetry: z.literal(true).default(true),
});

export type AppSettings = Readonly<z.infer<typeof SettingsSchema>>;

function optionalNonEmpty(raw: string | undefined): string | undefined {
  const trimmed = raw?.trim();
  return trimmed !== undefined && trimmed.length > 0 ? trimmed : undefined;
}

/**
 * Parse and freeze runtime settings from an environment record (telemetry scrubbing is always locked ON).
 */
export function loadSettings(
  env: Readonly<Record<string, string | undefined>> = process.env,
): AppSettings {
  const fulfillmentBaseUrl = optionalNonEmpty(env["APP_FULFILLMENT_URL"]);
  const otlpEndpoint = optionalNonEmpty(env["OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"]);
  const raw: Record<string, unknown> = {
    port: env["APP_PORT"] ?? "8787",
    host: env["APP_HOST"] ?? "127.0.0.1",
    dbPath: env["APP_DB_PATH"] ?? "./refsvc.db",
    migrationsDir: env["APP_MIGRATIONS_DIR"] ?? "./migrations",
    uiDistDir: env["APP_UI_DIST_DIR"] ?? "./dist/ui",
    fulfillmentTimeoutMs: env["APP_FULFILLMENT_TIMEOUT_MS"] ?? "2500",
    serviceName: env["OTEL_SERVICE_NAME"] ?? "refsvc-ts",
    scrubTelemetry: true,
    ...(fulfillmentBaseUrl !== undefined ? { fulfillmentBaseUrl } : {}),
    ...(otlpEndpoint !== undefined ? { otlpEndpoint } : {}),
  };
  return Object.freeze(SettingsSchema.parse(raw));
}
