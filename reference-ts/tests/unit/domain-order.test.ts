import { describe, expect, it } from "vitest";
import {
  applyOrderTransition,
  buildNewOrder,
  calculateOrderTotalCents,
  canTransitionOrder,
  CreateOrderInputSchema,
  InvalidOrderTransitionError,
} from "../../src/domain/order.ts";

describe("domain order pricing and two-phase CAS state machine", () => {
  it("calculates exact pricing with and without the 10-unit volume discount and rejects invalid inputs", () => {
    expect(calculateOrderTotalCents(1, 1500)).toBe(1500);
    expect(calculateOrderTotalCents(9, 1000)).toBe(9000);
    expect(calculateOrderTotalCents(10, 1000)).toBe(9000);
    expect(calculateOrderTotalCents(11, 333)).toBe(3296);

    expect(() => calculateOrderTotalCents(0, 1000)).toThrow(RangeError);
    expect(() => calculateOrderTotalCents(-1, 1000)).toThrow(RangeError);
    expect(() => calculateOrderTotalCents(1.5, 1000)).toThrow(RangeError);
    expect(() => calculateOrderTotalCents(1, 0)).toThrow(RangeError);
    expect(() => calculateOrderTotalCents(1, -50)).toThrow(RangeError);
    expect(() => calculateOrderTotalCents(1, 9.5)).toThrow(RangeError);
  });

  it("builds frozen orders and enforces created -> confirming -> confirmed/created and created -> cancelled transitions", () => {
    const order = buildNewOrder(
      {
        customerEmail: "buyer@example.com",
        itemSku: "WIDGET-100",
        quantity: 2,
        unitPriceCents: 1500,
      },
      "ord-1",
      "2026-12-15T10:00:00.000Z",
    );

    expect(Object.isFrozen(order)).toBe(true);
    expect(order.status).toBe("created");
    expect(order.version).toBe(1);
    expect(order.totalCents).toBe(3000);
    expect(order.fulfillmentRef).toBeNull();

    expect(canTransitionOrder("created", "confirming")).toBe(true);
    expect(canTransitionOrder("created", "cancelled")).toBe(true);
    expect(canTransitionOrder("created", "confirmed")).toBe(false);
    expect(canTransitionOrder("created", "created")).toBe(false);
    expect(canTransitionOrder("confirming", "confirmed")).toBe(true);
    expect(canTransitionOrder("confirming", "created")).toBe(true);
    expect(canTransitionOrder("confirming", "cancelled")).toBe(false);
    expect(canTransitionOrder("confirmed", "cancelled")).toBe(false);
    expect(canTransitionOrder("cancelled", "confirming")).toBe(false);

    const confirming = applyOrderTransition(order, "confirming", "2026-12-15T10:04:00.000Z");
    expect(confirming.status).toBe("confirming");
    expect(confirming.version).toBe(2);
    expect(confirming.fulfillmentRef).toBeNull();

    const rolledBack = applyOrderTransition(confirming, "created", "2026-12-15T10:04:30.000Z");
    expect(rolledBack.status).toBe("created");
    expect(rolledBack.version).toBe(3);

    const confirmed = applyOrderTransition(
      confirming,
      "confirmed",
      "2026-12-15T10:05:00.000Z",
      "ful-123",
    );
    expect(Object.isFrozen(confirmed)).toBe(true);
    expect(confirmed.status).toBe("confirmed");
    expect(confirmed.version).toBe(3);
    expect(confirmed.fulfillmentRef).toBe("ful-123");
    expect(confirmed.updatedAt).toBe("2026-12-15T10:05:00.000Z");

    const cancelled = applyOrderTransition(order, "cancelled", "2026-12-15T10:06:00.000Z");
    expect(cancelled.status).toBe("cancelled");
    expect(cancelled.version).toBe(2);
    expect(cancelled.fulfillmentRef).toBeNull();

    expect(() => applyOrderTransition(order, "confirmed", "2026-12-15T10:07:00.000Z")).toThrow(
      InvalidOrderTransitionError,
    );
    expect(() => applyOrderTransition(confirmed, "cancelled", "2026-12-15T10:07:00.000Z")).toThrow(
      InvalidOrderTransitionError,
    );
    expect(() => applyOrderTransition(cancelled, "confirming", "2026-12-15T10:07:00.000Z")).toThrow(
      InvalidOrderTransitionError,
    );
  });

  it("rejects unknown fields and invalid SKUs at the Zod boundary", () => {
    const extraField = CreateOrderInputSchema.safeParse({
      customerEmail: "buyer@example.com",
      itemSku: "WIDGET-100",
      quantity: 1,
      unitPriceCents: 100,
      unexpected: true,
    });
    expect(extraField.success).toBe(false);

    const badSku = CreateOrderInputSchema.safeParse({
      customerEmail: "buyer@example.com",
      itemSku: "bad sku!",
      quantity: 1,
      unitPriceCents: 100,
    });
    expect(badSku.success).toBe(false);
  });
});
