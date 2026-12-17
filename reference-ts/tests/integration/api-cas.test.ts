import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { z } from "zod";
import { startServer } from "../../src/bootstrap/server.ts";
import { loadSettings } from "../../src/config/settings.ts";
import { SqliteOrderRepository } from "../../src/db/sqlite-order-repo.ts";
import { createApiApp } from "../../src/interfaces/api/routes.ts";
import { createOrderApiClient } from "../../src/interfaces/ui/api-client.ts";
import { OrderConflictError, OrderService } from "../../src/services/order-service.ts";

const OrderEnvelopeSchema = z.object({
  order: z.object({
    id: z.string(),
    status: z.string(),
    version: z.number().int(),
    totalCents: z.number().int(),
    fulfillmentRef: z.string().nullable(),
  }),
});

const MIGRATIONS_DIR = path.resolve(import.meta.dirname, "..", "..", "migrations");
const UI_DIST_DIR = path.resolve(import.meta.dirname, "..", "..", "dist", "ui");
const tempDirs: string[] = [];

afterEach(() => {
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop();
    if (dir !== undefined) {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  }
});

describe("HTTP API, SQLite migrations, two-phase CAS ownership, and restart persistence", () => {
  it("creates, lists within query budget, enforces both SQL CAS predicates (status & version), and persists across restart", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "refsvc-ts-int-"));
    tempDirs.push(dir);
    const dbPath = path.join(dir, "orders.db");

    const settings = loadSettings({
      APP_PORT: "0",
      APP_HOST: "127.0.0.1",
      APP_DB_PATH: dbPath,
      APP_MIGRATIONS_DIR: MIGRATIONS_DIR,
      APP_UI_DIST_DIR: UI_DIST_DIR,
    });

    const server1 = await startServer(settings);
    let createdId = "";
    try {
      const healthRes = await fetch(`${server1.baseUrl}/health`);
      expect(healthRes.status).toBe(200);

      const badRes = await fetch(`${server1.baseUrl}/api/orders`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ customerEmail: "not-an-email" }),
      });
      expect(badRes.status).toBe(400);

      const createRes = await fetch(`${server1.baseUrl}/api/orders`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          customerEmail: "alice@example.com",
          itemSku: "WIDGET-9",
          quantity: 10,
          unitPriceCents: 1000,
        }),
      });
      expect(createRes.status).toBe(201);
      const createdBody = OrderEnvelopeSchema.parse(await createRes.json());
      createdId = createdBody.order.id;
      expect(createdBody.order.totalCents).toBe(9000);

      server1.repo.resetQueryCount();
      const listRes = await fetch(`${server1.baseUrl}/api/orders`);
      expect(listRes.status).toBe(200);
      expect(server1.repo.getQueryCount()).toBe(1);

      const secondConn = new SqliteOrderRepository(dbPath);
      try {
        const staleVersionSameStatus = secondConn.compareAndSwapStatus({
          id: createdId,
          expectedStatus: "created",
          expectedVersion: 99,
          nextStatus: "confirming",
          fulfillmentRef: null,
          updatedAt: "2026-12-15T12:00:00.000Z",
        });
        expect(staleVersionSameStatus).toBeNull();

        const staleStatusSameVersion = secondConn.compareAndSwapStatus({
          id: createdId,
          expectedStatus: "confirming",
          expectedVersion: 1,
          nextStatus: "confirmed",
          fulfillmentRef: "bad",
          updatedAt: "2026-12-15T12:00:00.000Z",
        });
        expect(staleStatusSameVersion).toBeNull();

        const reserved = secondConn.compareAndSwapStatus({
          id: createdId,
          expectedStatus: "created",
          expectedVersion: 1,
          nextStatus: "confirming",
          fulfillmentRef: null,
          updatedAt: "2026-12-15T12:00:00.000Z",
        });
        expect(reserved?.status).toBe("confirming");
        expect(reserved?.version).toBe(2);

        const finalized = secondConn.compareAndSwapStatus({
          id: createdId,
          expectedStatus: "confirming",
          expectedVersion: 2,
          nextStatus: "confirmed",
          fulfillmentRef: "conn-2-win",
          updatedAt: "2026-12-15T12:00:01.000Z",
        });
        expect(finalized?.status).toBe("confirmed");
        expect(finalized?.version).toBe(3);
      } finally {
        secondConn.close();
      }

      const staleCancelRes = await fetch(`${server1.baseUrl}/api/orders/${createdId}/cancel`, {
        method: "POST",
      });
      expect(staleCancelRes.status).toBe(409);
      expect((await fetch(`${server1.baseUrl}/api/orders/does-not-exist`)).status).toBe(404);
      expect(
        (
          await fetch(`${server1.baseUrl}/api/orders`, {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: "{bad-json",
          })
        ).status,
      ).toBe(400);
      expect((await fetch(`${server1.baseUrl}/api/nonexistent`)).status).toBe(404);
      const uiHtmlRes = await fetch(`${server1.baseUrl}/`);
      expect(uiHtmlRes.status).toBe(200);
      expect(await uiHtmlRes.text()).toContain("Order Desk");

      const apiClient = createOrderApiClient(server1.baseUrl);
      const clientCreated = await apiClient.createOrder({
        customerEmail: "client@example.com",
        itemSku: "CLIENT-1",
        quantity: 2,
        unitPriceCents: 1500,
      });
      const confirmedByClient = await apiClient.confirmOrder(clientCreated.id);
      expect(confirmedByClient.status).toBe("confirmed");
      expect(confirmedByClient.version).toBe(3);
      expect(confirmedByClient.fulfillmentRef).toContain("local-");
      await expect(apiClient.cancelOrder(clientCreated.id)).rejects.toThrow(/Cannot transition/);

      const secondOrder = await apiClient.createOrder({
        customerEmail: "client2@example.com",
        itemSku: "CLIENT-2",
        quantity: 1,
        unitPriceCents: 1000,
      });
      const cancelledByClient = await apiClient.cancelOrder(secondOrder.id);
      expect(cancelledByClient.status).toBe("cancelled");
      expect((await apiClient.listOrders()).length).toBeGreaterThanOrEqual(3);
      await expect(apiClient.confirmOrder("missing-id")).rejects.toThrow(/was not found/);
    } finally {
      await server1.close();
    }

    const server2 = await startServer(settings);
    try {
      const persistedRes = await fetch(`${server2.baseUrl}/api/orders/${createdId}`);
      expect(persistedRes.status).toBe(200);
      const persistedBody = OrderEnvelopeSchema.parse(await persistedRes.json());
      expect(persistedBody.order.status).toBe("confirmed");
      expect(persistedBody.order.version).toBe(3);
      expect(persistedBody.order.fulfillmentRef).toBe("conn-2-win");
    } finally {
      await server2.close();
    }
  });

  it("reserves durable CAS ownership before fulfillment dispatch so concurrent confirm+confirm and confirm+cancel dispatch at most once, and rolls back on failure", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "refsvc-ts-cas-race-"));
    tempDirs.push(dir);
    const dbPath = path.join(dir, "race.db");

    const repoA = new SqliteOrderRepository(dbPath, MIGRATIONS_DIR);
    const repoB = new SqliteOrderRepository(dbPath);
    try {
      const gate = Promise.withResolvers<void>();
      let dispatches = 0;
      const deferredFulfillment = {
        async dispatchOrder() {
          dispatches += 1;
          await gate.promise;
          return { referenceId: `dispatch-${String(dispatches)}` };
        },
      };

      const clock = { nowIso: () => "2026-12-16T00:00:00.000Z" };
      let idSeq = 0;
      const ids = {
        nextId: () => {
          idSeq += 1;
          return `ord-race-${String(idSeq)}`;
        },
      };

      const svcA = new OrderService({ repo: repoA, fulfillment: deferredFulfillment, clock, ids });
      const svcB = new OrderService({ repo: repoB, fulfillment: deferredFulfillment, clock, ids });

      const o1 = svcA.createOrder({
        customerEmail: "race1@example.com",
        itemSku: "RACE-1",
        quantity: 2,
        unitPriceCents: 500,
      });

      const confirmA = svcA.confirmOrder(o1.id);
      const confirmB = svcB.confirmOrder(o1.id);
      const cancelB = Promise.resolve().then(() => svcB.cancelOrder(o1.id));
      gate.resolve();

      const results = await Promise.allSettled([confirmA, confirmB, cancelB]);
      const fulfilled = results.filter((r) => r.status === "fulfilled");
      const rejected = results.filter((r) => r.status === "rejected");
      expect(fulfilled.length).toBe(1);
      expect(rejected.length).toBe(2);
      expect(dispatches).toBe(1);
      expect(repoA.findById(o1.id)?.status).toBe("confirmed");
      expect(repoA.findById(o1.id)?.version).toBe(3);

      const failingSvc = new OrderService({
        repo: repoA,
        fulfillment: {
          dispatchOrder() {
            return Promise.reject(new Error("downstream unavailable"));
          },
        },
        clock,
        ids,
      });
      const o2 = failingSvc.createOrder({
        customerEmail: "rollback@example.com",
        itemSku: "ROLLBACK-1",
        quantity: 1,
        unitPriceCents: 1000,
      });
      await expect(failingSvc.confirmOrder(o2.id)).rejects.toThrow(/downstream unavailable/);
      expect(repoA.findById(o2.id)?.status).toBe("created");
      expect(repoA.findById(o2.id)?.version).toBe(3);
    } finally {
      repoA.close();
      repoB.close();
    }
  });

  it("handles migration rollback, missing UI bundle, unexpected 500s, CAS conflict races, and API client error payloads", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "refsvc-ts-err-"));
    tempDirs.push(dir);
    const badMigDir = path.join(dir, "bad-migrations");
    fs.mkdirSync(badMigDir, { recursive: true });
    fs.writeFileSync(path.join(badMigDir, "0001_broken.sql"), "CREATE TABLE broken (;", "utf8");
    expect(() => new SqliteOrderRepository(path.join(dir, "bad.db"), badMigDir)).toThrow(/syntax/);

    const repo = new SqliteOrderRepository(path.join(dir, "err.db"), MIGRATIONS_DIR);
    try {
      const clock = { nowIso: () => "2026-12-16T00:00:00.000Z" };
      const ids = { nextId: () => "ord-err-1" };
      const casFailRepo = {
        create: (o: Parameters<typeof repo.create>[0]) => repo.create(o),
        findById: (id: string) => repo.findById(id),
        listAll: () => repo.listAll(),
        compareAndSwapStatus: () => null,
      };
      const svcFailReserve = new OrderService({
        repo: casFailRepo,
        fulfillment: { dispatchOrder: () => Promise.resolve({ referenceId: "r-1" }) },
        clock,
        ids,
      });
      expect(() =>
        svcFailReserve.createOrder({
          customerEmail: "bad",
          itemSku: "BAD!",
          quantity: 1,
          unitPriceCents: 100,
        }),
      ).toThrow(/Invalid/);
      const created = svcFailReserve.createOrder({
        customerEmail: "err@example.com",
        itemSku: "ERR-1",
        quantity: 1,
        unitPriceCents: 1000,
      });
      await expect(svcFailReserve.confirmOrder(created.id)).rejects.toThrow(OrderConflictError);
      expect(() => svcFailReserve.cancelOrder(created.id)).toThrow(OrderConflictError);

      let casCalls = 0;
      const failFinalizeRepo = {
        create: (o: Parameters<typeof repo.create>[0]) => repo.create(o),
        findById: (id: string) => repo.findById(id),
        listAll: () => repo.listAll(),
        compareAndSwapStatus: (p: Parameters<typeof repo.compareAndSwapStatus>[0]) => {
          casCalls += 1;
          return casCalls === 1 ? repo.compareAndSwapStatus(p) : null;
        },
      };
      const svcFailFinalize = new OrderService({
        repo: failFinalizeRepo,
        fulfillment: { dispatchOrder: () => Promise.resolve({ referenceId: "r-2" }) },
        clock,
        ids,
      });
      await expect(svcFailFinalize.confirmOrder(created.id)).rejects.toThrow(/lost reservation/);

      const appMissingUi = createApiApp(svcFailReserve, path.join(dir, "missing-dist"));
      expect((await appMissingUi.request("/")).status).toBe(404);
      const emptyUiDir = path.join(dir, "empty-dist");
      fs.mkdirSync(emptyUiDir, { recursive: true });
      fs.writeFileSync(path.join(emptyUiDir, "file.bin"), "abc", "utf8");
      const appEmptyUi = createApiApp(svcFailReserve, emptyUiDir);
      expect((await appEmptyUi.request("/")).status).toBe(404);
      expect((await appEmptyUi.request("/file.bin")).headers.get("content-type")).toBe(
        "application/octet-stream",
      );

      const crashingSvc = new OrderService({
        repo: {
          create: () => {
            throw new Error("boom-create");
          },
          findById: () => {
            throw new Error("boom-find");
          },
          listAll: () => {
            throw new Error("boom-list");
          },
          compareAndSwapStatus: () => null,
        },
        fulfillment: { dispatchOrder: () => Promise.resolve({ referenceId: "r-3" }) },
        clock,
        ids,
      });
      const crashApp = createApiApp(crashingSvc);
      expect((await crashApp.request("/api/orders")).status).toBe(500);
    } finally {
      repo.close();
    }

    const srv = await startServer(
      loadSettings({
        APP_PORT: "0",
        APP_HOST: "127.0.0.1",
        APP_DB_PATH: path.join(dir, "srv.db"),
        APP_MIGRATIONS_DIR: MIGRATIONS_DIR,
        APP_UI_DIST_DIR: path.join(dir, "no-ui"),
      }),
    );
    try {
      const badClient = createOrderApiClient(`${srv.baseUrl}/nonexistent`);
      await expect(badClient.listOrders()).rejects.toThrow(/Request failed \(404\)/);
      await expect(
        badClient.createOrder({
          customerEmail: "a@example.com",
          itemSku: "OK-1",
          quantity: 1,
          unitPriceCents: 100,
        }),
      ).rejects.toThrow(/Request failed \(404\)/);
    } finally {
      await srv.close();
      await srv.close();
    }
  });
});
