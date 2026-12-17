import { describe, expect, it } from "vitest";
import {
  FulfillmentClientError,
  HttpFulfillmentClient,
} from "../../src/clients/fulfillment-client.ts";
import { buildNewOrder } from "../../src/domain/order.ts";

const sampleOrder = buildNewOrder(
  {
    customerEmail: "buyer@example.com",
    itemSku: "SKU-42",
    quantity: 2,
    unitPriceCents: 1200,
  },
  "ord-42",
  "2026-12-15T10:00:00.000Z",
);

describe("HttpFulfillmentClient", () => {
  it("returns local fulfillment ref when no baseUrl is configured", async () => {
    const client = new HttpFulfillmentClient({ timeoutMs: 500 });
    const result = await client.dispatchOrder(sampleOrder);
    expect(result.referenceId).toBe("local-ord-42");
  });

  it("attaches AbortSignal.timeout and parses valid 200 responses while throwing on non-2xx or network error", async () => {
    let sawSignal = false;
    const okClient = new HttpFulfillmentClient({
      baseUrl: "http://127.0.0.1:9999",
      timeoutMs: 1000,
      fetchImpl: async (_input, init) => {
        sawSignal = init?.signal instanceof AbortSignal;
        return new Response(JSON.stringify({ referenceId: "remote-99" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      },
    });
    const okRes = await okClient.dispatchOrder(sampleOrder);
    expect(sawSignal).toBe(true);
    expect(okRes.referenceId).toBe("remote-99");

    const failClient = new HttpFulfillmentClient({
      baseUrl: "http://127.0.0.1:9999",
      timeoutMs: 1000,
      fetchImpl: async () => new Response("down", { status: 503 }),
    });
    await expect(failClient.dispatchOrder(sampleOrder)).rejects.toThrow(FulfillmentClientError);

    const errClient = new HttpFulfillmentClient({
      baseUrl: "http://127.0.0.1:9999",
      timeoutMs: 1000,
      fetchImpl: async () => Promise.reject(new Error("timeout")),
    });
    await expect(errClient.dispatchOrder(sampleOrder)).rejects.toThrow(FulfillmentClientError);
  });
});
