/**
 * Direct node:sqlite persistence with explicit SQL migrations and atomic CAS state transitions.
 */

import fs from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { z } from "zod";
import { ORDER_STATUSES, type OrderRecord, type OrderStatus } from "../domain/order.ts";
import type { OrderRepositoryPort } from "../domain/ports.ts";

const OrderRowSchema = z.strictObject({
  id: z.string(),
  customer_email: z.string(),
  item_sku: z.string(),
  quantity: z.number().int(),
  unit_price_cents: z.number().int(),
  total_cents: z.number().int(),
  status: z.enum(ORDER_STATUSES),
  version: z.number().int(),
  fulfillment_ref: z.string().nullable(),
  created_at: z.string(),
  updated_at: z.string(),
});

function rowToOrder(raw: unknown): OrderRecord {
  const row = OrderRowSchema.parse(raw);
  return Object.freeze({
    id: row.id,
    customerEmail: row.customer_email,
    itemSku: row.item_sku,
    quantity: row.quantity,
    unitPriceCents: row.unit_price_cents,
    totalCents: row.total_cents,
    status: row.status,
    version: row.version,
    fulfillmentRef: row.fulfillment_ref,
    createdAt: row.created_at,
    updatedAt: row.updated_at,
  });
}

/**
 * Apply all unapplied SQL migrations in lexical order inside transactions.
 */
function applyMigrations(db: DatabaseSync, migrationsDir: string): readonly string[] {
  db.exec(
    "CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL);",
  );
  const existingRows = db.prepare("SELECT version FROM schema_migrations").all();
  const applied = new Set<string>();
  for (const row of existingRows) {
    const version = (row as { version?: unknown }).version;
    if (typeof version === "string") {
      applied.add(version);
    }
  }
  const files = fs
    .readdirSync(migrationsDir)
    .filter((name) => name.endsWith(".sql"))
    .toSorted();
  const newlyApplied: string[] = [];
  for (const fileName of files) {
    if (applied.has(fileName)) {
      continue;
    }
    const sql = fs.readFileSync(path.join(migrationsDir, fileName), "utf8");
    db.exec("BEGIN IMMEDIATE");
    try {
      db.exec(sql);
      db.prepare("INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)").run(
        fileName,
        new Date().toISOString(),
      );
      db.exec("COMMIT");
      newlyApplied.push(fileName);
    } catch (error: unknown) {
      db.exec("ROLLBACK");
      throw error;
    }
  }
  return newlyApplied;
}

/**
 * SQLite-backed OrderRepositoryPort with WAL mode, busy timeout, and query telemetry count.
 */
export class SqliteOrderRepository implements OrderRepositoryPort {
  private readonly db: DatabaseSync;
  private queryCounter = 0;

  constructor(dbPath: string, migrationsDir?: string) {
    if (dbPath !== ":memory:") {
      fs.mkdirSync(path.dirname(path.resolve(dbPath)), { recursive: true });
    }
    this.db = new DatabaseSync(dbPath);
    this.db.exec(
      "PRAGMA journal_mode = WAL; PRAGMA busy_timeout = 5000; PRAGMA foreign_keys = ON;",
    );
    if (migrationsDir !== undefined) {
      applyMigrations(this.db, migrationsDir);
    }
  }

  public getQueryCount(): number {
    return this.queryCounter;
  }

  public resetQueryCount(): void {
    this.queryCounter = 0;
  }

  public close(): void {
    this.db.close();
  }

  public create(order: OrderRecord): OrderRecord {
    this.queryCounter += 1;
    const row = this.db
      .prepare(
        `INSERT INTO orders (
          id, customer_email, item_sku, quantity, unit_price_cents, total_cents,
          status, version, fulfillment_ref, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        RETURNING *`,
      )
      .get(
        order.id,
        order.customerEmail,
        order.itemSku,
        order.quantity,
        order.unitPriceCents,
        order.totalCents,
        order.status,
        order.version,
        order.fulfillmentRef,
        order.createdAt,
        order.updatedAt,
      );
    return rowToOrder(row);
  }

  public findById(id: string): OrderRecord | null {
    this.queryCounter += 1;
    const row = this.db.prepare("SELECT * FROM orders WHERE id = ?").get(id);
    return row !== undefined ? rowToOrder(row) : null;
  }

  public listAll(): readonly OrderRecord[] {
    this.queryCounter += 1;
    const rows = this.db.prepare("SELECT * FROM orders ORDER BY created_at DESC, id DESC").all();
    return rows.map((row) => rowToOrder(row));
  }

  public compareAndSwapStatus(params: {
    readonly id: string;
    readonly expectedStatus: OrderStatus;
    readonly expectedVersion: number;
    readonly nextStatus: OrderStatus;
    readonly fulfillmentRef: string | null;
    readonly updatedAt: string;
  }): OrderRecord | null {
    this.queryCounter += 1;
    const row = this.db
      .prepare(
        `UPDATE orders
         SET status = ?, version = version + 1, fulfillment_ref = COALESCE(?, fulfillment_ref), updated_at = ?
         WHERE id = ? AND status = ? AND version = ?
         RETURNING *`,
      )
      .get(
        params.nextStatus,
        params.fulfillmentRef,
        params.updatedAt,
        params.id,
        params.expectedStatus,
        params.expectedVersion,
      );
    return row !== undefined ? rowToOrder(row) : null;
  }
}
