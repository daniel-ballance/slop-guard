/**
 * @vitest-environment jsdom
 */

import { act, cleanup, render, screen } from "@testing-library/react";
import { userEvent } from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import type { CreateOrderInput, OrderRecord } from "../../src/domain/order.ts";
import { App } from "../../src/interfaces/ui/App.tsx";
import type { OrderApiClient } from "../../src/interfaces/ui/api-client.ts";

afterEach(() => {
  cleanup();
});

function createFakeApi(
  initial: readonly OrderRecord[] = [],
  failNextCreate = false,
): OrderApiClient {
  let store = [...initial];
  let shouldFail = failNextCreate;
  let seq = 1;
  return {
    listOrders: async () => Promise.resolve(store),
    createOrder: async (input: CreateOrderInput) => {
      if (shouldFail) {
        shouldFail = false;
        throw new Error("Upstream validation failed");
      }
      const created: OrderRecord = {
        id: `ord-${String(seq++)}`,
        customerEmail: input.customerEmail,
        itemSku: input.itemSku,
        quantity: input.quantity,
        unitPriceCents: input.unitPriceCents,
        totalCents: input.quantity * input.unitPriceCents,
        status: "created",
        version: 1,
        fulfillmentRef: null,
        createdAt: "2026-12-15T10:00:00.000Z",
        updatedAt: "2026-12-15T10:00:00.000Z",
      };
      store = [created, ...store];
      return Promise.resolve(created);
    },
    confirmOrder: async (orderId: string) => {
      const target = store.find((o) => o.id === orderId);
      if (target === undefined) {
        throw new Error("Order not found");
      }
      const updated: OrderRecord = {
        ...target,
        status: "confirmed",
        version: target.version + 1,
        fulfillmentRef: "ref-ui-1",
      };
      store = store.map((o) => (o.id === orderId ? updated : o));
      return Promise.resolve(updated);
    },
    cancelOrder: async (orderId: string) => {
      const target = store.find((o) => o.id === orderId);
      if (target === undefined) {
        throw new Error("Order not found");
      }
      const updated: OrderRecord = {
        ...target,
        status: "cancelled",
        version: target.version + 1,
      };
      store = store.map((o) => (o.id === orderId ? updated : o));
      return Promise.resolve(updated);
    },
  };
}

describe("React 19 Order Desk UI", () => {
  it("renders empty state, surfaces server errors in an accessible alert, creates an order, and confirms it", async () => {
    const user = userEvent.setup();
    const api = createFakeApi([], true);

    const initialPromise = api.listOrders();
    await act(async () => {
      render(<App client={api} initialOrdersPromise={initialPromise} />);
    });

    expect(await screen.findByText(/No orders yet/i)).toBeTruthy();

    await user.type(screen.getByLabelText("Customer Email"), "jane@example.com");
    await user.click(screen.getByRole("button", { name: "Create Order" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Upstream validation failed");

    await user.click(screen.getByRole("button", { name: "Create Order" }));
    await user.click(await screen.findByRole("button", { name: "Confirm WIDGET-100" }));
    expect(await screen.findByText(/confirmed/i)).toBeTruthy();
    expect(screen.getByText(/Ref ref-ui-1/)).toBeTruthy();

    await user.type(screen.getByLabelText("Customer Email"), "bob@example.com");
    await user.clear(screen.getByLabelText("Item SKU"));
    await user.type(screen.getByLabelText("Item SKU"), "bad sku!");
    await user.click(screen.getByRole("button", { name: "Create Order" }));
    expect((await screen.findByRole("alert")).textContent).toBeTruthy();

    await user.clear(screen.getByLabelText("Item SKU"));
    await user.type(screen.getByLabelText("Item SKU"), "CANCEL-2");
    await user.clear(screen.getByLabelText("Quantity"));
    await user.type(screen.getByLabelText("Quantity"), "3");
    await user.clear(screen.getByLabelText("Unit Price (cents)"));
    await user.type(screen.getByLabelText("Unit Price (cents)"), "2000");
    await user.click(screen.getByRole("button", { name: "Create Order" }));
    await user.click(await screen.findByRole("button", { name: "Cancel CANCEL-2" }));
    expect(await screen.findByText(/cancelled/i)).toBeTruthy();
  });
});
