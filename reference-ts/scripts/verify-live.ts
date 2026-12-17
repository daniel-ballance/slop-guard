/**
 * Live verification harness proving compiled server + built React 19 UI + two-server SQLite CAS + decoded OTLP + Playwright/CDP/axe + tmux PTY.
 */

import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import type { AddressInfo } from "node:net";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";
import { AxeBuilder } from "@axe-core/playwright";
import { chromium } from "playwright";
import { z } from "zod";
import { SqliteOrderRepository } from "../src/db/sqlite-order-repo.ts";
import {
  decodeOtlpTraceBatches,
  extractFeatureMapFlowIds,
  scanZipForForbiddenSubstrings,
} from "./verify-live-decoders.ts";

const OrderBodySchema = z.object({
  order: z.object({
    id: z.string(),
    status: z.string(),
    version: z.number().int(),
    totalCents: z.number().int(),
  }),
});

const OrderListBodySchema = z.object({
  orders: z.array(z.object({ itemSku: z.string() })),
});

const ROOT = path.resolve(import.meta.dirname, "..");
const MAX_UI_GZIP_BYTES = 150_000;
const MIN_REACT_COMPILER_SENTINELS = 4;

interface OtlpCapture {
  readonly endpoint: string;
  readonly payloads: Buffer[];
  readonly close: () => Promise<void>;
}

interface FlowResult {
  readonly id: string;
  readonly ok: boolean;
  readonly details: Record<string, unknown>;
}

interface SpawnedServer {
  readonly proc: ChildProcess;
  readonly baseUrl: string;
  readonly logs: string[];
  readonly stop: () => Promise<void>;
}

function extractPort(address: string | AddressInfo | null): number {
  if (typeof address === "object" && address !== null) {
    return address.port;
  }
  throw new Error("Expected TCP AddressInfo from server.address()");
}

function sha256File(filePath: string): string {
  return crypto.createHash("sha256").update(fs.readFileSync(filePath)).digest("hex");
}

function tryGitHeadSha(): string | null {
  try {
    return execFileSync("git", ["rev-parse", "HEAD"], {
      cwd: ROOT,
      encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
    }).trim();
  } catch {
    return null;
  }
}

const PackageVersionSchema = z.object({ version: z.string() });

function readSlopGuardVersion(): string {
  const pkgPath = path.resolve(ROOT, "..", "ts", "package.json");
  if (!fs.existsSync(pkgPath)) {
    return "unknown";
  }
  const parsed = PackageVersionSchema.safeParse(JSON.parse(fs.readFileSync(pkgPath, "utf8")));
  return parsed.success ? parsed.data.version : "unknown";
}

function findChromiumExecutable(): string | undefined {
  for (const candidate of [
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome",
  ]) {
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }
  return undefined;
}

function startLocalOtlpCollector(): Promise<OtlpCapture> {
  const payloads: Buffer[] = [];
  const server = http.createServer((req, res) => {
    const chunks: Buffer[] = [];
    req.on("data", (chunk: Buffer) => {
      chunks.push(chunk);
    });
    req.on("end", () => {
      const body = Buffer.concat(chunks);
      const isGzip = req.headers["content-encoding"] === "gzip";
      payloads.push(isGzip ? zlib.gunzipSync(body) : body);
      res.writeHead(200, { "content-type": "application/x-protobuf" });
      res.end();
    });
  });

  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      const port = extractPort(server.address());
      resolve({
        endpoint: `http://127.0.0.1:${String(port)}/v1/traces`,
        payloads,
        close: () =>
          new Promise<void>((done) => {
            server.close(() => {
              done();
            });
          }),
      });
    });
  });
}

function createHermeticEnv(overrides: Readonly<Record<string, string>>): NodeJS.ProcessEnv {
  const clean: NodeJS.ProcessEnv = {};
  for (const [key, val] of Object.entries(process.env)) {
    if (key.startsWith("OTEL_") || key.startsWith("APP_")) {
      continue;
    }
    clean[key] = val;
  }
  return { ...clean, ...overrides };
}

function measureUiBundleAndCompiler(uiDistDir: string): {
  readonly totalGzipBytes: number;
  readonly jsFiles: number;
  readonly uiMemoSentinelCount: number;
} {
  const assetsDir = path.join(uiDistDir, "assets");
  const files = fs.existsSync(assetsDir)
    ? fs.readdirSync(assetsDir).filter((name) => name.endsWith(".js"))
    : [];
  let totalGzipBytes = 0;
  let uiMemoSentinelCount = 0;
  for (const file of files) {
    const raw = fs.readFileSync(path.join(assetsDir, file));
    totalGzipBytes += zlib.gzipSync(raw).byteLength;
    const text = raw.toString("utf8");
    const matches = text.match(/memo_cache_sentinel|useMemoCache/g);
    uiMemoSentinelCount += matches?.length ?? 0;
  }
  return { totalGzipBytes, jsFiles: files.length, uiMemoSentinelCount };
}

async function waitForHealth(baseUrl: string, timeoutMs = 10_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  const poll = async (): Promise<void> => {
    try {
      const res = await fetch(`${baseUrl}/health`);
      if (res.ok) {
        return;
      }
    } catch {
      if (Date.now() >= deadline) {
        throw new Error(
          `Server at ${baseUrl} did not become healthy within ${String(timeoutMs)}ms.`,
        );
      }
    }
    if (Date.now() >= deadline) {
      throw new Error(`Server at ${baseUrl} did not become healthy within ${String(timeoutMs)}ms.`);
    }
    await new Promise((r) => setTimeout(r, 80));
    await poll();
  };
  await poll();
}

async function getFreePort(): Promise<number> {
  const server = http.createServer();
  await new Promise<void>((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      resolve();
    });
  });
  const port = extractPort(server.address());
  await new Promise<void>((resolve) => {
    server.close(() => {
      resolve();
    });
  });
  return port;
}

async function stopProcessCleanly(proc: ChildProcess): Promise<void> {
  if (proc.exitCode !== null) {
    return;
  }
  let forcedKill = false;
  proc.kill("SIGTERM");
  await new Promise<void>((resolve) => {
    const timer = setTimeout(() => {
      forcedKill = true;
      proc.kill("SIGKILL");
      resolve();
    }, 5000);
    proc.once("exit", () => {
      clearTimeout(timer);
      resolve();
    });
  });
  if (forcedKill) {
    throw new Error("Compiled server did not shut down cleanly on SIGTERM (required SIGKILL).");
  }
}

async function spawnCompiledServer(options: {
  readonly serverEntry: string;
  readonly cwd: string;
  readonly port: number;
  readonly dbPath: string;
  readonly migrationsDir: string;
  readonly uiDistDir: string;
  readonly otlpEndpoint?: string;
}): Promise<SpawnedServer> {
  const logs: string[] = [];
  const proc = spawn(process.execPath, [options.serverEntry, "serve"], {
    cwd: options.cwd,
    env: createHermeticEnv({
      APP_PORT: String(options.port),
      APP_HOST: "127.0.0.1",
      APP_DB_PATH: options.dbPath,
      APP_MIGRATIONS_DIR: options.migrationsDir,
      APP_UI_DIST_DIR: options.uiDistDir,
      OTEL_SERVICE_NAME: "refsvc-ts-live",
      ...(options.otlpEndpoint !== undefined
        ? { OTEL_EXPORTER_OTLP_TRACES_ENDPOINT: options.otlpEndpoint }
        : {}),
    }),
    stdio: ["ignore", "pipe", "pipe"],
  });
  proc.stdout.on("data", (chunk: Buffer) => logs.push(chunk.toString("utf8")));
  proc.stderr.on("data", (chunk: Buffer) => logs.push(chunk.toString("utf8")));
  const baseUrl = `http://127.0.0.1:${String(options.port)}`;
  try {
    await waitForHealth(baseUrl);
  } catch (error: unknown) {
    await stopProcessCleanly(proc).catch(() => undefined);
    throw error;
  }
  return { proc, baseUrl, logs, stop: () => stopProcessCleanly(proc) };
}

async function runIsolatedOtlpCanaryFlow(options: {
  readonly serverEntry: string;
  readonly tempWorkDir: string;
  readonly migrationsDir: string;
  readonly uiDistDir: string;
  readonly canaryEmail: string;
  readonly canarySecret: string;
}): Promise<{
  readonly otlpBatches: number;
  readonly decodedSpanCount: number;
  readonly totalBytes: number;
  readonly piiLeaked: boolean;
  readonly secretLeaked: boolean;
}> {
  const collector = await startLocalOtlpCollector();
  const canaryDb = path.join(options.tempWorkDir, "otlp-canary.db");
  const port = await getFreePort();
  const srv = await spawnCompiledServer({
    serverEntry: options.serverEntry,
    cwd: options.tempWorkDir,
    port,
    dbPath: canaryDb,
    migrationsDir: options.migrationsDir,
    uiDistDir: options.uiDistDir,
    otlpEndpoint: collector.endpoint,
  });

  try {
    const createRes = await fetch(`${srv.baseUrl}/api/orders`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        customerEmail: options.canaryEmail,
        itemSku: "OTLP-CANARY-1",
        quantity: 2,
        unitPriceCents: 500,
      }),
    });
    if (createRes.status !== 201) {
      throw new Error(`Canary create returned ${String(createRes.status)}`);
    }
    const secretProbe = await fetch(`${srv.baseUrl}/api/orders/${options.canarySecret}/confirm`, {
      method: "POST",
    });
    if (secretProbe.status !== 404) {
      throw new Error(`Secret probe expected 404, got ${String(secretProbe.status)}`);
    }
  } finally {
    await srv.stop();
    await collector.close();
  }

  if (collector.payloads.length === 0) {
    throw new Error("Local OTLP collector received zero trace export batches.");
  }
  const decoded = decodeOtlpTraceBatches(collector.payloads);
  const decodedJoined = decoded.strings.join("\n");
  const rawOtlpLatin1 = Buffer.concat(collector.payloads).toString("latin1");
  const combinedLogs = srv.logs.join("\n");

  if (decoded.spanCount < 2) {
    throw new Error(`Expected >= 2 decoded OTLP spans, got ${String(decoded.spanCount)}`);
  }
  if (!decodedJoined.includes("order-create-ok") || !decodedJoined.includes("[Scrubbed:")) {
    throw new Error("Decoded OTLP spans missing benign marker or [Scrubbed:] sentinel.");
  }
  for (const canary of [options.canaryEmail, options.canarySecret]) {
    if (
      decodedJoined.includes(canary) ||
      rawOtlpLatin1.includes(canary) ||
      combinedLogs.includes(canary)
    ) {
      throw new Error(`Canary '${canary}' leaked into OTLP spans or server logs!`);
    }
  }

  return {
    otlpBatches: collector.payloads.length,
    decodedSpanCount: decoded.spanCount,
    totalBytes: Buffer.concat(collector.payloads).byteLength,
    piiLeaked: false,
    secretLeaked: false,
  };
}

async function runBrowserFlows(
  baseUrl: string,
  artifactDir: string,
  forbiddenCanaries: readonly string[],
): Promise<{
  readonly ok: boolean;
  readonly chromiumVersion: string;
  readonly desktopA11yViolations: number;
  readonly mobileA11yViolations: number;
  readonly cdpMetricsCount: number;
  readonly alertFocused: boolean;
  readonly traceZipCanaryLeaked: boolean;
  readonly uiCreatedSku: string;
}> {
  const executablePath = findChromiumExecutable();
  const browser = await chromium.launch({
    headless: true,
    ...(executablePath !== undefined ? { executablePath } : {}),
  });
  const chromiumVersion = browser.version();
  const uiCreatedSku = "LIVE-UI-900";

  try {
    const desktopCtx = await browser.newContext({
      viewport: { width: 1280, height: 800 },
      reducedMotion: "reduce",
    });
    await desktopCtx.tracing.start({ screenshots: true, snapshots: true });
    const page = await desktopCtx.newPage();
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    const failedRequests: string[] = [];
    page.on("console", (msg) => {
      if (msg.type() === "error") {
        consoleErrors.push(msg.text());
      }
    });
    page.on("pageerror", (err) => pageErrors.push(err.message));
    page.on("requestfailed", (req) => failedRequests.push(`${req.method()} ${req.url()}`));

    const cdp = await desktopCtx.newCDPSession(page);
    await cdp.send("Performance.enable");
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.getByRole("heading", { name: "Order Desk" }).waitFor();

    await page.getByLabel("Customer Email").focus();
    await page.keyboard.type("desktop.buyer@example.com");
    await page.getByLabel("Item SKU").fill("invalid sku!");
    await page.getByRole("button", { name: "Create Order" }).click();
    await page.getByRole("alert").waitFor();
    const alertFocused = await page.evaluate(
      () => document.activeElement?.getAttribute("role") === "alert",
    );
    if (!alertFocused) {
      throw new Error("Expected keyboard focus to move to [role=alert] after invalid submission.");
    }

    await page.getByLabel("Item SKU").fill(uiCreatedSku);
    await page.getByLabel("Quantity").fill("4");
    await page.getByLabel("Unit Price (cents)").fill("2500");
    const postPromise = page.waitForResponse(
      (res) => res.url().endsWith("/api/orders") && res.request().method() === "POST",
    );
    await page.getByRole("button", { name: "Create Order" }).click();
    const postRes = await postPromise;
    if (postRes.status() !== 201) {
      throw new Error(
        `Expected UI POST /api/orders to return 201, got ${String(postRes.status())}`,
      );
    }
    await page.getByText(uiCreatedSku).first().waitFor();

    const desktopAxe = await new AxeBuilder({ page }).analyze();
    const desktopSevere = desktopAxe.violations.filter(
      (v) => v.impact === "critical" || v.impact === "serious",
    );
    const cdpMetrics = await cdp.send("Performance.getMetrics");
    const desktopZip = path.join(artifactDir, "playwright_trace_desktop.zip");
    await page.screenshot({ path: path.join(artifactDir, "web_ui_desktop.png"), fullPage: true });
    await desktopCtx.tracing.stop({ path: desktopZip });
    await desktopCtx.close();

    const mobileCtx = await browser.newContext({
      viewport: { width: 390, height: 844 },
      reducedMotion: "reduce",
    });
    await mobileCtx.tracing.start({ screenshots: true, snapshots: true });
    const mPage = await mobileCtx.newPage();
    mPage.on("console", (msg) => {
      if (msg.type() === "error") {
        consoleErrors.push(msg.text());
      }
    });
    mPage.on("pageerror", (err) => pageErrors.push(err.message));
    mPage.on("requestfailed", (req) => failedRequests.push(`${req.method()} ${req.url()}`));
    await mPage.goto(baseUrl, { waitUntil: "networkidle" });
    await mPage.getByText(uiCreatedSku).first().waitFor();
    const mobileAxe = await new AxeBuilder({ page: mPage }).analyze();
    const mobileSevere = mobileAxe.violations.filter(
      (v) => v.impact === "critical" || v.impact === "serious",
    );
    const mobileZip = path.join(artifactDir, "playwright_trace_mobile.zip");
    await mPage.screenshot({ path: path.join(artifactDir, "web_ui_mobile.png"), fullPage: true });
    await mobileCtx.tracing.stop({ path: mobileZip });
    await mobileCtx.close();

    const zipLeaks = [
      ...scanZipForForbiddenSubstrings(desktopZip, forbiddenCanaries),
      ...scanZipForForbiddenSubstrings(mobileZip, forbiddenCanaries),
    ];
    if (zipLeaks.length > 0) {
      throw new Error(`Canary leaked into Playwright trace ZIPs: ${zipLeaks.join(", ")}`);
    }
    if (consoleErrors.length > 0 || pageErrors.length > 0 || failedRequests.length > 0) {
      throw new Error(
        `Browser runtime errors: console=${JSON.stringify(consoleErrors)} page=${JSON.stringify(pageErrors)} req=${JSON.stringify(failedRequests)}`,
      );
    }
    if (desktopSevere.length > 0 || mobileSevere.length > 0) {
      throw new Error(
        `Accessibility failures: desktop=${String(desktopSevere.length)} mobile=${String(mobileSevere.length)}`,
      );
    }
    if (cdpMetrics.metrics.length === 0) {
      throw new Error("CDP Performance.getMetrics returned empty metrics.");
    }

    return {
      ok: true,
      chromiumVersion,
      desktopA11yViolations: desktopSevere.length,
      mobileA11yViolations: mobileSevere.length,
      cdpMetricsCount: cdpMetrics.metrics.length,
      alertFocused,
      traceZipCanaryLeaked: false,
      uiCreatedSku,
    };
  } finally {
    await browser.close();
  }
}

async function runTmuxPtyFlow(
  serverEntry: string,
  tempWorkDir: string,
  migrationsDir: string,
  uiDistDir: string,
  artifactDir: string,
): Promise<{ readonly ok: boolean; readonly sessionName: string; readonly versionOut: string }> {
  const sessionName = `refsvc-ts-pty-${String(process.pid)}`;
  const ptyPort = await getFreePort();
  const ptyDb = path.join(tempWorkDir, "pty.db");
  const versionOut = execFileSync(process.execPath, [serverEntry, "version"], {
    encoding: "utf8",
  }).trim();

  let result: {
    readonly ok: boolean;
    readonly sessionName: string;
    readonly versionOut: string;
  } | null = null;
  let caughtErr: unknown = null;
  try {
    const cmd = [
      `APP_PORT=${String(ptyPort)}`,
      "APP_HOST=127.0.0.1",
      `APP_DB_PATH=${JSON.stringify(ptyDb)}`,
      `APP_MIGRATIONS_DIR=${JSON.stringify(migrationsDir)}`,
      `APP_UI_DIST_DIR=${JSON.stringify(uiDistDir)}`,
      `${JSON.stringify(process.execPath)} ${JSON.stringify(serverEntry)} serve`,
    ].join(" ");
    execFileSync("tmux", ["new-session", "-d", "-s", sessionName, cmd]);
    execFileSync("tmux", ["set-option", "-t", sessionName, "remain-on-exit", "on"]);
    await waitForHealth(`http://127.0.0.1:${String(ptyPort)}`, 8000);
    execFileSync("tmux", ["send-keys", "-t", sessionName, "C-c"]);
    await new Promise((r) => setTimeout(r, 800));
    const paneCapture = execFileSync(
      "tmux",
      ["capture-pane", "-p", "-J", "-S", "-50", "-t", sessionName],
      { encoding: "utf8" },
    );
    fs.writeFileSync(path.join(artifactDir, "tmux_pty.txt"), paneCapture, "utf8");
    if (!paneCapture.includes("server.started") || !paneCapture.includes("server.stopped")) {
      throw new Error(`tmux pane missing server.started/server.stopped:\n${paneCapture}`);
    }
    result = { ok: true, sessionName, versionOut };
  } catch (error: unknown) {
    caughtErr = error;
  } finally {
    try {
      execFileSync("tmux", ["kill-session", "-t", sessionName], { stdio: "ignore" });
    } catch {
      fs.writeFileSync(
        path.join(artifactDir, "tmux_cleanup.txt"),
        "session-exited-cleanly\n",
        "utf8",
      );
    }
  }
  let sessionStillExists = false;
  try {
    execFileSync("tmux", ["has-session", "-t", sessionName], { stdio: "ignore" });
    sessionStillExists = true;
  } catch {
    sessionStillExists = false;
  }
  if (sessionStillExists) {
    throw new Error(`tmux session ${sessionName} lingered after cleanup!`);
  }
  if (caughtErr !== null || result === null) {
    throw caughtErr instanceof Error ? caughtErr : new Error(String(caughtErr));
  }
  return result;
}

function verifyIndependentSqlCasPredicates(dbPath: string, orderId: string): void {
  const probeConn = new SqliteOrderRepository(dbPath);
  try {
    const staleVer = probeConn.compareAndSwapStatus({
      id: orderId,
      expectedStatus: "created",
      expectedVersion: 99,
      nextStatus: "confirming",
      fulfillmentRef: null,
      updatedAt: "2026-12-16T00:00:00.000Z",
    });
    const staleStatus = probeConn.compareAndSwapStatus({
      id: orderId,
      expectedStatus: "confirming",
      expectedVersion: 1,
      nextStatus: "confirmed",
      fulfillmentRef: "bad",
      updatedAt: "2026-12-16T00:00:00.000Z",
    });
    if (staleVer !== null || staleStatus !== null) {
      throw new Error("Independent SQL CAS connection failed to reject stale version or status!");
    }
  } finally {
    probeConn.close();
  }
}

async function runLiveVerification(): Promise<void> {
  const runId = new Date().toISOString().replaceAll(":", "-").replaceAll(".", "-");
  const artifactDir = path.join(ROOT, "artifacts", "live", runId);
  fs.mkdirSync(artifactDir, { recursive: true });
  const tempWorkDir = fs.mkdtempSync(path.join(os.tmpdir(), "refsvc-ts-live-"));
  const dbPath = path.join(tempWorkDir, "live.db");
  const serverEntry = path.join(ROOT, "dist", "server", "interfaces", "cli", "main.js");
  const migrationsDir = path.join(ROOT, "migrations");
  const uiDistDir = path.join(ROOT, "dist", "ui");
  const canaryEmail = "live.canary.pii@example.com";
  const canarySecret = "sk-live-verify99999999";
  const flows: FlowResult[] = [];
  let failureMessage: string | null = null;

  try {
    if (!fs.existsSync(serverEntry)) {
      throw new Error(`Compiled server missing at ${serverEntry}. Run pnpm run build first.`);
    }

    const bundle = measureUiBundleAndCompiler(uiDistDir);
    if (bundle.jsFiles === 0 || bundle.totalGzipBytes > MAX_UI_GZIP_BYTES) {
      throw new Error(
        `UI gzip budget violation: ${String(bundle.totalGzipBytes)} bytes across ${String(bundle.jsFiles)} JS files.`,
      );
    }
    if (bundle.uiMemoSentinelCount < MIN_REACT_COMPILER_SENTINELS) {
      throw new Error(
        `React Compiler memo sentinels below floor: found ${String(bundle.uiMemoSentinelCount)} (need >= ${String(MIN_REACT_COMPILER_SENTINELS)}).`,
      );
    }
    flows.push({ id: "bundle-budget", ok: true, details: bundle });

    const otlpDetails = await runIsolatedOtlpCanaryFlow({
      serverEntry,
      tempWorkDir,
      migrationsDir,
      uiDistDir,
      canaryEmail,
      canarySecret,
    });
    flows.push({ id: "otlp-export-and-scrubbing", ok: true, details: otlpDetails });

    execFileSync(process.execPath, [serverEntry, "migrate"], {
      cwd: tempWorkDir,
      env: createHermeticEnv({ APP_DB_PATH: dbPath, APP_MIGRATIONS_DIR: migrationsDir }),
      stdio: "pipe",
    });

    const portA = await getFreePort();
    const portB = await getFreePort();
    const srvA = await spawnCompiledServer({
      serverEntry,
      cwd: tempWorkDir,
      port: portA,
      dbPath,
      migrationsDir,
      uiDistDir,
    });
    const srvB = await spawnCompiledServer({
      serverEntry,
      cwd: tempWorkDir,
      port: portB,
      dbPath,
      migrationsDir,
      uiDistDir,
    });

    let racedOrderId = "";
    let winnerStatus = "";
    let winnerVersion = 0;

    try {
      const healthRes = await fetch(`${srvA.baseUrl}/health`);
      if (healthRes.status !== 200) {
        throw new Error(`/health returned ${String(healthRes.status)}`);
      }
      flows.push({ id: "health-and-migrations", ok: true, details: { status: healthRes.status } });

      const badRes = await fetch(`${srvA.baseUrl}/api/orders`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ customerEmail: "bad" }),
      });
      if (badRes.status !== 400) {
        throw new Error(`Expected 400 on invalid order, got ${String(badRes.status)}`);
      }

      const createRes = await fetch(`${srvA.baseUrl}/api/orders`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          customerEmail: "race.buyer@example.com",
          itemSku: "CAS-RACE-1",
          quantity: 10,
          unitPriceCents: 1000,
        }),
      });
      if (createRes.status !== 201) {
        throw new Error(`Expected 201 on create, got ${String(createRes.status)}`);
      }
      const createdJson = OrderBodySchema.parse(await createRes.json());
      racedOrderId = createdJson.order.id;
      if (createdJson.order.totalCents !== 9000) {
        throw new Error(
          `Expected discounted total 9000, got ${String(createdJson.order.totalCents)}`,
        );
      }
      flows.push({
        id: "http-crud-and-validation",
        ok: true,
        details: { createdOrderId: racedOrderId, totalCents: createdJson.order.totalCents },
      });

      verifyIndependentSqlCasPredicates(dbPath, racedOrderId);
      const [confirmRes, cancelRes] = await Promise.all([
        fetch(`${srvA.baseUrl}/api/orders/${racedOrderId}/confirm`, { method: "POST" }),
        fetch(`${srvB.baseUrl}/api/orders/${racedOrderId}/cancel`, { method: "POST" }),
      ]);
      const statuses = [confirmRes.status, cancelRes.status].toSorted((a, b) => a - b);
      if (statuses[0] !== 200 || statuses[1] !== 409) {
        throw new Error(`Expected two-server CAS race [200, 409], got ${JSON.stringify(statuses)}`);
      }
      const readback = OrderBodySchema.parse(
        await (await fetch(`${srvB.baseUrl}/api/orders/${racedOrderId}`)).json(),
      );
      winnerStatus = readback.order.status;
      winnerVersion = readback.order.version;

      const browserInfo = await runBrowserFlows(srvA.baseUrl, artifactDir, [
        canaryEmail,
        canarySecret,
      ]);
      const listAfterUi = OrderListBodySchema.parse(
        await (await fetch(`${srvA.baseUrl}/api/orders`)).json(),
      );
      if (!listAfterUi.orders.some((o) => o.itemSku === browserInfo.uiCreatedSku)) {
        throw new Error("Order submitted from React UI was not found in backend GET /api/orders.");
      }
      flows.push({ id: "browser-desktop-and-mobile-axe", ok: true, details: browserInfo });
    } finally {
      await srvA.stop();
      await srvB.stop();
    }

    const portC = await getFreePort();
    const srvC = await spawnCompiledServer({
      serverEntry,
      cwd: tempWorkDir,
      port: portC,
      dbPath,
      migrationsDir,
      uiDistDir,
    });
    try {
      const afterRestart = OrderBodySchema.parse(
        await (await fetch(`${srvC.baseUrl}/api/orders/${racedOrderId}`)).json(),
      );
      const expectedVer = winnerStatus === "confirmed" ? 3 : 2;
      if (
        afterRestart.order.status !== winnerStatus ||
        afterRestart.order.version !== winnerVersion ||
        afterRestart.order.version !== expectedVer
      ) {
        throw new Error("Restarted server did not preserve two-server CAS-winning order state.");
      }
      flows.push({
        id: "concurrent-cas-and-restart",
        ok: true,
        details: {
          persistedStatus: afterRestart.order.status,
          version: afterRestart.order.version,
          independentSqlCasChecked: true,
        },
      });
    } finally {
      await srvC.stop();
    }

    const tmuxInfo = await runTmuxPtyFlow(
      serverEntry,
      tempWorkDir,
      migrationsDir,
      uiDistDir,
      artifactDir,
    );
    flows.push({ id: "tmux-pty-cli-and-sigint", ok: true, details: tmuxInfo });

    const declaredFlows = extractFeatureMapFlowIds(
      path.join(ROOT, "verification", "feature_map.yaml"),
    );
    const executedIds = new Set(flows.filter((f) => f.ok).map((f) => f.id));
    const missingFlows = declaredFlows.filter((id) => !executedIds.has(id));
    if (missingFlows.length > 0) {
      throw new Error(`Feature map flows not executed: ${missingFlows.join(", ")}`);
    }
  } catch (error: unknown) {
    failureMessage = error instanceof Error ? error.message : String(error);
  } finally {
    fs.rmSync(tempWorkDir, { recursive: true, force: true });
    const artifactSha256s: Record<string, string> = {};
    for (const file of fs.readdirSync(artifactDir).toSorted()) {
      const abs = path.join(artifactDir, file);
      if (fs.statSync(abs).isFile()) {
        artifactSha256s[file] = sha256File(abs);
      }
    }
    const report = {
      runId,
      ok: failureMessage === null,
      failureMessage,
      commitSha: tryGitHeadSha(),
      guardVersion: readSlopGuardVersion(),
      nodeVersion: process.version,
      pnpmLockSha256: sha256File(path.join(ROOT, "pnpm-lock.yaml")),
      featureMapSha256: sha256File(path.join(ROOT, "verification", "feature_map.yaml")),
      slopGuardPolicySha256: sha256File(path.join(ROOT, "slop-guard.toml")),
      artifactSha256s,
      flows,
    };
    fs.writeFileSync(
      path.join(artifactDir, "report.json"),
      `${JSON.stringify(report, null, 2)}\n`,
      "utf8",
    );
    const summaryLines = [
      `# Live Verification Report (${runId})`,
      "",
      `- Status: **${report.ok ? "PASS" : "FAIL"}**`,
      `- Node: \`${report.nodeVersion}\` · slop-guard-ts: \`${report.guardVersion}\``,
      `- Lockfile SHA-256: \`${report.pnpmLockSha256.slice(0, 16)}\``,
      ...flows.map(
        (flow) => `- [${flow.ok ? "x" : " "}] \`${flow.id}\`: \`${JSON.stringify(flow.details)}\``,
      ),
      ...(failureMessage !== null ? ["", `**Failure:** ${failureMessage}`] : []),
    ];
    fs.writeFileSync(path.join(artifactDir, "summary.md"), `${summaryLines.join("\n")}\n`, "utf8");
    console.log(`Live proof bundle written to ${artifactDir}`);
    if (failureMessage !== null) {
      console.error(`Live verification FAILED: ${failureMessage}`);
      process.exitCode = 1;
    }
  }
}

await runLiveVerification();
