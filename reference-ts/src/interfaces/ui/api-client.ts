/**
 * Browser-safe API client validating server responses with Zod (zero Node or DB imports).
 */

import { z } from "zod";
import {
  CreateOrderInputSchema,
  ORDER_STATUSES,
  type CreateOrderInput,
  type OrderRecord,
} from "../../domain/order.ts";

const OrderRecordSchema = z.strictObject({
  id: z.string(),
  customerEmail: z.string(),
  itemSku: z.string(),
  quantity: z.number().int(),
  unitPriceCents: z.number().int(),
  totalCents: z.number().int(),
  status: z.enum(ORDER_STATUSES),
  version: z.number().int(),
  fulfillmentRef: z.string().nullable(),
  createdAt: z.string(),
  updatedAt: z.string(),
});

const OrderListResponseSchema = z.strictObject({
  orders: z.array(OrderRecordSchema),
});

const SingleOrderResponseSchema = z.strictObject({
  order: OrderRecordSchema,
});

const ApiErrorSchema = z.object({
  message: z.string().optional(),
  error: z.string().optional(),
});

export interface OrderApiClient {
  readonly listOrders: () => Promise<readonly OrderRecord[]>;
  readonly createOrder: (input: CreateOrderInput) => Promise<OrderRecord>;
  readonly confirmOrder: (orderId: string) => Promise<OrderRecord>;
  readonly cancelOrder: (orderId: string) => Promise<OrderRecord>;
}

async function readErrorMessage(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    const parsed = ApiErrorSchema.safeParse(body);
    if (parsed.success) {
      return (
        parsed.data.message ?? parsed.data.error ?? `Request failed (${String(response.status)})`
      );
    }
  } catch {
    return `Request failed (${String(response.status)})`;
  }
  return `Request failed (${String(response.status)})`;
}

/**
 * Create a browser-safe HTTP client for the Order Desk API.
 */
export function createOrderApiClient(baseUrl = ""): OrderApiClient {
  return {
    listOrders: async (): Promise<readonly OrderRecord[]> => {
      const response = await fetch(`${baseUrl}/api/orders`);
      if (!response.ok) {
        throw new Error(await readErrorMessage(response));
      }
      const data: unknown = await response.json();
      return OrderListResponseSchema.parse(data).orders;
    },
    createOrder: async (input: CreateOrderInput): Promise<OrderRecord> => {
      const validated = CreateOrderInputSchema.parse(input);
      const response = await fetch(`${baseUrl}/api/orders`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(validated),
      });
      if (!response.ok) {
        throw new Error(await readErrorMessage(response));
      }
      const data: unknown = await response.json();
      return SingleOrderResponseSchema.parse(data).order;
    },
    confirmOrder: async (orderId: string): Promise<OrderRecord> => {
      const response = await fetch(`${baseUrl}/api/orders/${encodeURIComponent(orderId)}/confirm`, {
        method: "POST",
      });
      if (!response.ok) {
        throw new Error(await readErrorMessage(response));
      }
      const data: unknown = await response.json();
      return SingleOrderResponseSchema.parse(data).order;
    },
    cancelOrder: async (orderId: string): Promise<OrderRecord> => {
      const response = await fetch(`${baseUrl}/api/orders/${encodeURIComponent(orderId)}/cancel`, {
        method: "POST",
      });
      if (!response.ok) {
        throw new Error(await readErrorMessage(response));
      }
      const data: unknown = await response.json();
      return SingleOrderResponseSchema.parse(data).order;
    },
  };
}
