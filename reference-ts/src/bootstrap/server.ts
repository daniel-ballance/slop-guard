/**
 * Single composition root wiring SQLite, OTel, Hono, and graceful SIGINT/SIGTERM shutdown.
 */

import crypto from "node:crypto";
import { serve } from "@hono/node-server";
import { HttpFulfillmentClient } from "../clients/fulfillment-client.ts";
import { loadSettings, type AppSettings } from "../config/settings.ts";
import { SqliteOrderRepository } from "../db/sqlite-order-repo.ts";
import { createApiApp } from "../interfaces/api/routes.ts";
import { OrderService } from "../services/order-service.ts";
import { logStructured, startTelemetry } from "../telemetry/setup.ts";

export interface RunningServer {
  readonly port: number;
  readonly baseUrl: string;
  readonly repo: SqliteOrderRepository;
  readonly close: () => Promise<void>;
}

/**
 * Boot the complete refsvc-ts server over TCP and return a handle with clean teardown.
 */
export async function startServer(settings: AppSettings = loadSettings()): Promise<RunningServer> {
  const telemetry = startTelemetry({
    serviceName: settings.serviceName,
    scrubEnabled: settings.scrubTelemetry,
    ...(settings.otlpEndpoint !== undefined ? { otlpEndpoint: settings.otlpEndpoint } : {}),
  });

  const repo = new SqliteOrderRepository(settings.dbPath, settings.migrationsDir);
  const fulfillment = new HttpFulfillmentClient({
    timeoutMs: settings.fulfillmentTimeoutMs,
    ...(settings.fulfillmentBaseUrl !== undefined ? { baseUrl: settings.fulfillmentBaseUrl } : {}),
  });
  const service = new OrderService({
    repo,
    fulfillment,
    clock: { nowIso: () => new Date().toISOString() },
    ids: { nextId: () => crypto.randomUUID() },
    scrubLogs: settings.scrubTelemetry,
  });

  const app = createApiApp(service, settings.uiDistDir);

  const server = await new Promise<ReturnType<typeof serve>>((resolve) => {
    const instance = serve(
      { fetch: app.fetch, port: settings.port, hostname: settings.host },
      () => {
        resolve(instance);
      },
    );
  });

  const addr = server.address();
  const boundPort = typeof addr === "object" && addr !== null ? addr.port : settings.port;
  const baseUrl = `http://${settings.host}:${String(boundPort)}`;
  logStructured(
    "info",
    "server.started",
    { baseUrl, dbPath: settings.dbPath },
    { scrub: settings.scrubTelemetry },
  );

  let closed = false;
  const close = async (): Promise<void> => {
    if (closed) {
      return;
    }
    closed = true;
    await new Promise<void>((resolve) => {
      server.close(() => {
        resolve();
      });
    });
    repo.close();
    await telemetry.shutdown();
    logStructured("info", "server.stopped", { baseUrl }, { scrub: settings.scrubTelemetry });
  };

  return { port: boundPort, baseUrl, repo, close };
}

/**
 * Run server in foreground until SIGINT or SIGTERM triggers graceful flush and exit.
 */
export async function runServerForever(settings: AppSettings = loadSettings()): Promise<void> {
  const running = await startServer(settings);
  const shutdown = (): void => {
    void running.close().finally(() => {
      process.exit(0);
    });
  };
  process.once("SIGINT", shutdown);
  process.once("SIGTERM", shutdown);
}
