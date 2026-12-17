/**
 * Pure domain model, strict Zod boundary schemas, deterministic pricing, and two-phase CAS state transitions.
 */

import { z } from "zod";

export const ORDER_STATUSES = ["created", "confirming", "confirmed", "cancelled"] as const;
export type OrderStatus = (typeof ORDER_STATUSES)[number];

export const CreateOrderInputSchema = z.strictObject({
  customerEmail: z.string().email().max(200),
  itemSku: z
    .string()
    .trim()
    .min(2)
    .max(64)
    .regex(/^[A-Z0-9-]+$/),
  quantity: z.number().int().min(1).max(100),
  unitPriceCents: z.number().int().min(100).max(10_000_000),
});

export type CreateOrderInput = Readonly<z.infer<typeof CreateOrderInputSchema>>;

export interface OrderRecord {
  readonly id: string;
  readonly customerEmail: string;
  readonly itemSku: string;
  readonly quantity: number;
  readonly unitPriceCents: number;
  readonly totalCents: number;
  readonly status: OrderStatus;
  readonly version: number;
  readonly fulfillmentRef: string | null;
  readonly createdAt: string;
  readonly updatedAt: string;
}

/**
 * Raised when a state transition violates the order state machine invariants.
 */
export class InvalidOrderTransitionError extends Error {
  public readonly currentStatus: OrderStatus;
  public readonly attemptedStatus: OrderStatus;

  constructor(currentStatus: OrderStatus, attemptedStatus: OrderStatus) {
    super(`Cannot transition order from '${currentStatus}' to '${attemptedStatus}'.`);
    this.name = "InvalidOrderTransitionError";
    this.currentStatus = currentStatus;
    this.attemptedStatus = attemptedStatus;
  }
}

/**
 * Calculate order total with deterministic volume discount (10% off for quantity >= 10).
 */
export function calculateOrderTotalCents(quantity: number, unitPriceCents: number): number {
  if (!Number.isInteger(quantity) || quantity < 1) {
    throw new RangeError("quantity must be a positive integer");
  }
  if (!Number.isInteger(unitPriceCents) || unitPriceCents < 1) {
    throw new RangeError("unitPriceCents must be a positive integer");
  }
  const gross = quantity * unitPriceCents;
  if (quantity >= 10) {
    return Math.floor((gross * 90) / 100);
  }
  return gross;
}

/**
 * Return true if transitioning an order from `from` to `to` is valid.
 */
export function canTransitionOrder(from: OrderStatus, to: OrderStatus): boolean {
  if (from === "created") {
    return to === "confirming" || to === "cancelled";
  }
  if (from === "confirming") {
    return to === "confirmed" || to === "created";
  }
  return false;
}

/**
 * Construct a frozen new OrderRecord from validated input, ID, and timestamp.
 */
export function buildNewOrder(input: CreateOrderInput, id: string, nowIso: string): OrderRecord {
  const parsed = CreateOrderInputSchema.parse(input);
  const totalCents = calculateOrderTotalCents(parsed.quantity, parsed.unitPriceCents);
  return Object.freeze({
    id,
    customerEmail: parsed.customerEmail,
    itemSku: parsed.itemSku,
    quantity: parsed.quantity,
    unitPriceCents: parsed.unitPriceCents,
    totalCents,
    status: "created",
    version: 1,
    fulfillmentRef: null,
    createdAt: nowIso,
    updatedAt: nowIso,
  });
}

/**
 * Return a new frozen OrderRecord advanced to `targetStatus`, incrementing version.
 */
export function applyOrderTransition(
  order: OrderRecord,
  targetStatus: OrderStatus,
  nowIso: string,
  fulfillmentRef: string | null = null,
): OrderRecord {
  if (!canTransitionOrder(order.status, targetStatus)) {
    throw new InvalidOrderTransitionError(order.status, targetStatus);
  }
  return Object.freeze({
    ...order,
    status: targetStatus,
    version: order.version + 1,
    fulfillmentRef: targetStatus === "confirmed" ? fulfillmentRef : order.fulfillmentRef,
    updatedAt: nowIso,
  });
}
