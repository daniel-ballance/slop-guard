/**
 * Order use-case orchestration with OpenTelemetry tracing, structured logs, and two-phase CAS ownership before dispatch.
 */

import { SpanStatusCode, trace } from "@opentelemetry/api";
import {
  applyOrderTransition,
  buildNewOrder,
  type CreateOrderInput,
  type OrderRecord,
} from "../domain/order.ts";
import type {
  ClockPort,
  FulfillmentClientPort,
  IdGeneratorPort,
  OrderRepositoryPort,
} from "../domain/ports.ts";
import { logStructured } from "../telemetry/setup.ts";

/**
 * Raised when a requested order ID does not exist.
 */
export class OrderNotFoundError extends Error {
  constructor(orderId: string) {
    super(`Order '${orderId}' was not found.`);
    this.name = "OrderNotFoundError";
  }
}

/**
 * Raised when an optimistic CAS update loses a concurrent race or invalid transition.
 */
export class OrderConflictError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "OrderConflictError";
  }
}

export interface OrderServiceDeps {
  readonly repo: OrderRepositoryPort;
  readonly fulfillment: FulfillmentClientPort;
  readonly clock: ClockPort;
  readonly ids: IdGeneratorPort;
  readonly scrubLogs?: boolean;
}

const tracer = trace.getTracer("refsvc-ts.order-service");

/**
 * Application service coordinating domain transitions, durable CAS reservation, and fulfillment dispatch.
 */
export class OrderService {
  private readonly repo: OrderRepositoryPort;
  private readonly fulfillment: FulfillmentClientPort;
  private readonly clock: ClockPort;
  private readonly ids: IdGeneratorPort;
  private readonly scrubLogs: boolean;

  constructor(deps: OrderServiceDeps) {
    this.repo = deps.repo;
    this.fulfillment = deps.fulfillment;
    this.clock = deps.clock;
    this.ids = deps.ids;
    this.scrubLogs = deps.scrubLogs ?? true;
  }

  public createOrder(input: CreateOrderInput): OrderRecord {
    return tracer.startActiveSpan("orders.create", (span) => {
      try {
        const order = buildNewOrder(input, this.ids.nextId(), this.clock.nowIso());
        span.setAttributes({
          "order.id": order.id,
          "order.sku": order.itemSku,
          "order.quantity": order.quantity,
          "order.total_cents": order.totalCents,
          "customer.email": order.customerEmail,
          "telemetry.marker": "order-create-ok",
        });
        const stored = this.repo.create(order);
        logStructured(
          "info",
          "order.created",
          {
            orderId: stored.id,
            itemSku: stored.itemSku,
            customerEmail: stored.customerEmail,
            marker: "order-create-ok",
          },
          { scrub: this.scrubLogs },
        );
        return stored;
      } catch (error: unknown) {
        span.setStatus({
          code: SpanStatusCode.ERROR,
          message: error instanceof Error ? error.message : String(error),
        });
        throw error;
      } finally {
        span.end();
      }
    });
  }

  public listOrders(): readonly OrderRecord[] {
    return tracer.startActiveSpan("orders.list", (span) => {
      try {
        const items = this.repo.listAll();
        span.setAttribute("orders.count", items.length);
        return items;
      } finally {
        span.end();
      }
    });
  }

  public getOrder(orderId: string): OrderRecord {
    const found = this.repo.findById(orderId);
    if (found === null) {
      throw new OrderNotFoundError(orderId);
    }
    return found;
  }

  private reserveForConfirmation(orderId: string): OrderRecord {
    const existing = this.getOrder(orderId);
    applyOrderTransition(existing, "confirming", this.clock.nowIso());
    const reserved = this.repo.compareAndSwapStatus({
      id: existing.id,
      expectedStatus: "created",
      expectedVersion: existing.version,
      nextStatus: "confirming",
      fulfillmentRef: null,
      updatedAt: this.clock.nowIso(),
    });
    if (reserved === null) {
      throw new OrderConflictError(
        `Order '${orderId}' changed concurrently before reservation (expected version ${String(existing.version)}).`,
      );
    }
    return reserved;
  }

  private async dispatchAndFinalize(reserved: OrderRecord): Promise<OrderRecord> {
    let dispatchRef: string;
    try {
      const dispatch = await this.fulfillment.dispatchOrder(reserved);
      dispatchRef = dispatch.referenceId;
    } catch (dispatchError: unknown) {
      this.repo.compareAndSwapStatus({
        id: reserved.id,
        expectedStatus: "confirming",
        expectedVersion: reserved.version,
        nextStatus: "created",
        fulfillmentRef: null,
        updatedAt: this.clock.nowIso(),
      });
      throw dispatchError;
    }
    const confirmed = this.repo.compareAndSwapStatus({
      id: reserved.id,
      expectedStatus: "confirming",
      expectedVersion: reserved.version,
      nextStatus: "confirmed",
      fulfillmentRef: dispatchRef,
      updatedAt: this.clock.nowIso(),
    });
    if (confirmed === null) {
      throw new OrderConflictError(
        `Order '${reserved.id}' lost reservation ownership during confirmation finalization.`,
      );
    }
    return confirmed;
  }

  public async confirmOrder(orderId: string): Promise<OrderRecord> {
    return tracer.startActiveSpan("orders.confirm", async (span) => {
      try {
        span.setAttribute("order.id", orderId);
        const reserved = this.reserveForConfirmation(orderId);
        const updated = await this.dispatchAndFinalize(reserved);
        span.setAttribute("order.version", updated.version);
        logStructured(
          "info",
          "order.confirmed",
          { orderId: updated.id, version: updated.version, fulfillmentRef: updated.fulfillmentRef },
          { scrub: this.scrubLogs },
        );
        return updated;
      } catch (error: unknown) {
        span.setStatus({
          code: SpanStatusCode.ERROR,
          message: error instanceof Error ? error.message : String(error),
        });
        throw error;
      } finally {
        span.end();
      }
    });
  }

  public cancelOrder(orderId: string): OrderRecord {
    return tracer.startActiveSpan("orders.cancel", (span) => {
      try {
        span.setAttribute("order.id", orderId);
        const existing = this.getOrder(orderId);
        applyOrderTransition(existing, "cancelled", this.clock.nowIso());
        const updated = this.repo.compareAndSwapStatus({
          id: existing.id,
          expectedStatus: "created",
          expectedVersion: existing.version,
          nextStatus: "cancelled",
          fulfillmentRef: null,
          updatedAt: this.clock.nowIso(),
        });
        if (updated === null) {
          throw new OrderConflictError(
            `Order '${orderId}' changed concurrently (expected version ${String(existing.version)}).`,
          );
        }
        span.setAttribute("order.version", updated.version);
        return updated;
      } catch (error: unknown) {
        span.setStatus({
          code: SpanStatusCode.ERROR,
          message: error instanceof Error ? error.message : String(error),
        });
        throw error;
      } finally {
        span.end();
      }
    });
  }
}
