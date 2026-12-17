/**
 * Pure domain port interfaces for persistence, outbound fulfillment, clock, and ID generation.
 */

import type { OrderRecord, OrderStatus } from "./order.ts";

export interface ClockPort {
  readonly nowIso: () => string;
}

export interface IdGeneratorPort {
  readonly nextId: () => string;
}

export interface FulfillmentResult {
  readonly referenceId: string;
}

export interface FulfillmentClientPort {
  readonly dispatchOrder: (order: OrderRecord) => Promise<FulfillmentResult>;
}

export interface OrderRepositoryPort {
  readonly create: (order: OrderRecord) => OrderRecord;
  readonly findById: (id: string) => OrderRecord | null;
  readonly listAll: () => readonly OrderRecord[];
  readonly compareAndSwapStatus: (params: {
    readonly id: string;
    readonly expectedStatus: OrderStatus;
    readonly expectedVersion: number;
    readonly nextStatus: OrderStatus;
    readonly fulfillmentRef: string | null;
    readonly updatedAt: string;
  }) => OrderRecord | null;
}
