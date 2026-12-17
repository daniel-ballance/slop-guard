/**
 * Hono 5 HTTP API routes, strict Zod request validation, error mapping, and static UI serving.
 */

import fs from "node:fs";
import path from "node:path";
import { Hono } from "hono";
import { ZodError } from "zod";
import { CreateOrderInputSchema, InvalidOrderTransitionError } from "../../domain/order.ts";
import {
  OrderConflictError,
  OrderNotFoundError,
  type OrderService,
} from "../../services/order-service.ts";

const CONTENT_TYPES: Readonly<Record<string, string>> = {
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
};

function readSafeStaticFile(
  uiDistDir: string,
  reqPath: string,
): {
  readonly body: Buffer;
  readonly contentType: string;
} | null {
  const rootAbs = path.resolve(uiDistDir);
  if (!fs.existsSync(rootAbs)) {
    return null;
  }
  const cleanRel = reqPath === "/" ? "index.html" : reqPath.replace(/^\/+/, "");
  const candidate = path.resolve(rootAbs, cleanRel);
  if (
    !candidate.startsWith(`${rootAbs}${path.sep}`) &&
    candidate !== path.join(rootAbs, "index.html")
  ) {
    return null;
  }
  const finalPath =
    fs.existsSync(candidate) && fs.statSync(candidate).isFile()
      ? candidate
      : path.join(rootAbs, "index.html");
  if (!fs.existsSync(finalPath)) {
    return null;
  }
  const ext = path.extname(finalPath).toLowerCase();
  return {
    body: fs.readFileSync(finalPath),
    contentType: CONTENT_TYPES[ext] ?? "application/octet-stream",
  };
}

function mountStaticUiRoutes(app: Hono, uiDistDir: string): void {
  app.get("*", (ctx) => {
    if (ctx.req.path.startsWith("/api/")) {
      return ctx.json({ error: "not_found", message: "Route not found." }, 404);
    }
    const asset = readSafeStaticFile(uiDistDir, ctx.req.path);
    if (asset === null) {
      return ctx.text("UI bundle not built.", 404);
    }
    return new Response(new Uint8Array(asset.body), {
      status: 200,
      headers: { "content-type": asset.contentType },
    });
  });
}

function registerErrorHandler(app: Hono): void {
  app.onError((error, ctx) => {
    if (error instanceof ZodError) {
      return ctx.json({ error: "validation_error", issues: error.issues }, 400);
    }
    if (error instanceof OrderNotFoundError) {
      return ctx.json({ error: "not_found", message: error.message }, 404);
    }
    if (error instanceof InvalidOrderTransitionError || error instanceof OrderConflictError) {
      return ctx.json({ error: "conflict", message: error.message }, 409);
    }
    return ctx.json({ error: "internal_error", message: "Unexpected server error." }, 500);
  });
}

/**
 * Create the Hono HTTP application bound to an OrderService instance.
 */
export function createApiApp(service: OrderService, uiDistDir?: string): Hono {
  const app = new Hono();
  registerErrorHandler(app);

  app.get("/health", (ctx) => ctx.json({ status: "ok" }));
  app.get("/api/orders", (ctx) => ctx.json({ orders: service.listOrders() }));
  app.get("/api/orders/:id", (ctx) => ctx.json({ order: service.getOrder(ctx.req.param("id")) }));

  app.post("/api/orders", async (ctx) => {
    let rawBody: unknown;
    try {
      rawBody = await ctx.req.json();
    } catch {
      return ctx.json({ error: "invalid_json", message: "Request body must be valid JSON." }, 400);
    }
    const parsed = CreateOrderInputSchema.parse(rawBody);
    return ctx.json({ order: service.createOrder(parsed) }, 201);
  });

  app.post("/api/orders/:id/confirm", async (ctx) => {
    const updated = await service.confirmOrder(ctx.req.param("id"));
    return ctx.json({ order: updated }, 200);
  });

  app.post("/api/orders/:id/cancel", (ctx) => {
    return ctx.json({ order: service.cancelOrder(ctx.req.param("id")) }, 200);
  });

  if (uiDistDir !== undefined) {
    mountStaticUiRoutes(app, uiDistDir);
  }
  return app;
}
