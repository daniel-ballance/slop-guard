/**
 * Outbound HTTP fulfillment client with mandatory AbortSignal.timeout() protection.
 */

import { z } from "zod";
import type { OrderRecord } from "../domain/order.ts";
import type { FulfillmentClientPort, FulfillmentResult } from "../domain/ports.ts";

const FulfillmentResponseSchema = z.strictObject({
  referenceId: z.string().min(1),
});

/**
 * Raised when an outbound fulfillment request times out or fails with a non-2xx response.
 */
export class FulfillmentClientError extends Error {
  public readonly statusCode: number | null;

  constructor(message: string, statusCode: number | null = null) {
    super(message);
    this.name = "FulfillmentClientError";
    this.statusCode = statusCode;
  }
}

/**
 * HTTP fulfillment client enforcing AbortSignal.timeout() on every outbound fetch call.
 */
export class HttpFulfillmentClient implements FulfillmentClientPort {
  private readonly baseUrl: string | undefined;
  private readonly timeoutMs: number;
  private readonly fetchImpl: typeof fetch;

  constructor(options: {
    readonly baseUrl?: string;
    readonly timeoutMs: number;
    readonly fetchImpl?: typeof fetch;
  }) {
    this.baseUrl = options.baseUrl;
    this.timeoutMs = options.timeoutMs;
    this.fetchImpl = options.fetchImpl ?? fetch;
  }

  public async dispatchOrder(order: OrderRecord): Promise<FulfillmentResult> {
    if (this.baseUrl === undefined) {
      return { referenceId: `local-${order.id.slice(0, 8)}` };
    }
    const targetUrl = new URL("/dispatch", this.baseUrl);
    let response: Response;
    try {
      response = await this.fetchImpl(targetUrl, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          orderId: order.id,
          itemSku: order.itemSku,
          quantity: order.quantity,
        }),
        signal: AbortSignal.timeout(this.timeoutMs),
      });
    } catch (error: unknown) {
      const msg = error instanceof Error ? error.message : String(error);
      throw new FulfillmentClientError(`Fulfillment request failed: ${msg}`, null);
    }
    if (!response.ok) {
      throw new FulfillmentClientError(
        `Fulfillment service returned HTTP ${String(response.status)}`,
        response.status,
      );
    }
    const payload: unknown = await response.json();
    return FulfillmentResponseSchema.parse(payload);
  }
}
