import { array, assert, constantFrom, integer, property } from "fast-check";
import { describe, expect, it } from "vitest";
import {
  applyOrderTransition,
  buildNewOrder,
  calculateOrderTotalCents,
  InvalidOrderTransitionError,
  type OrderRecord,
  type OrderStatus,
} from "../../src/domain/order.ts";

describe("property and stateful invariants for orders", () => {
  it("preserves non-negative bounded pricing invariants across arbitrary quantities and prices", () => {
    assert(
      property(
        integer({ min: 1, max: 100 }),
        integer({ min: 100, max: 1_000_000 }),
        (qty, price) => {
          const total = calculateOrderTotalCents(qty, price);
          const gross = qty * price;
          const expected = qty >= 10 ? Math.floor((gross * 90) / 100) : gross;
          expect(total).toBeGreaterThan(0);
          expect(total).toBeLessThanOrEqual(gross);
          expect(total).toBe(expected);
        },
      ),
      { seed: 20261215, numRuns: 100 },
    );
  });

  it("enforces two-phase reservation and terminal-state immutability across arbitrary command sequences", () => {
    const actionsArb = array(
      constantFrom<OrderStatus>("created", "confirming", "confirmed", "cancelled"),
      { minLength: 1, maxLength: 8 },
    );

    assert(
      property(actionsArb, (actions) => {
        const initial: OrderRecord = buildNewOrder(
          {
            customerEmail: "prop@example.com",
            itemSku: "PROP-1",
            quantity: 3,
            unitPriceCents: 500,
          },
          "ord-prop",
          "2026-12-15T10:00:00.000Z",
        );

        const pathChoice = actions[0] === "cancelled" ? "cancelled" : "confirmed";
        const terminal =
          pathChoice === "cancelled"
            ? applyOrderTransition(initial, "cancelled", "2026-12-15T10:01:00.000Z")
            : applyOrderTransition(
                applyOrderTransition(initial, "confirming", "2026-12-15T10:01:00.000Z"),
                "confirmed",
                "2026-12-15T10:02:00.000Z",
                "ref-prop",
              );

        expect(terminal.status).toBe(pathChoice);
        expect(terminal.version).toBe(pathChoice === "cancelled" ? 2 : 3);

        for (const followUp of actions) {
          expect(() =>
            applyOrderTransition(terminal, followUp, "2026-12-15T10:03:00.000Z"),
          ).toThrow(InvalidOrderTransitionError);
        }
      }),
      { seed: 20261215, numRuns: 100 },
    );
  });
});
