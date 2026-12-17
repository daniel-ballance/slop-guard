/**
 * Accessible order list using stable domain IDs as React keys and explicit empty/action states.
 */

import type { JSX } from "react";
import type { OrderRecord } from "../../../domain/order.ts";

export interface OrderListProps {
  readonly orders: readonly OrderRecord[];
  readonly busyOrderId: string | null;
  readonly onConfirm: (orderId: string) => Promise<void>;
  readonly onCancel: (orderId: string) => Promise<void>;
}

interface OrderRowProps {
  readonly order: OrderRecord;
  readonly isBusy: boolean;
  readonly onConfirm: (orderId: string) => Promise<void>;
  readonly onCancel: (orderId: string) => Promise<void>;
}

function formatUsd(cents: number): string {
  return `$${(cents / 100).toFixed(2)}`;
}

function OrderRow({ order, isBusy, onConfirm, onCancel }: OrderRowProps): JSX.Element {
  return (
    <li
      style={{
        border: "1px solid #d1d5db",
        borderRadius: "0.5rem",
        padding: "0.75rem",
        display: "flex",
        flexWrap: "wrap",
        justifyContent: "space-between",
        gap: "0.5rem",
      }}
    >
      <div>
        <strong>{order.itemSku}</strong> — {String(order.quantity)} ×{" "}
        {formatUsd(order.unitPriceCents)} = <span>{formatUsd(order.totalCents)}</span>
        <div style={{ fontSize: "0.9rem", color: "#374151" }}>
          Status: <strong>{order.status}</strong> (v{String(order.version)})
          {order.fulfillmentRef !== null ? ` · Ref ${order.fulfillmentRef}` : ""}
        </div>
      </div>
      {order.status === "created" ? (
        <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
          <button
            type="button"
            disabled={isBusy}
            onClick={() => {
              void onConfirm(order.id);
            }}
          >
            Confirm {order.itemSku}
          </button>
          <button
            type="button"
            disabled={isBusy}
            onClick={() => {
              void onCancel(order.id);
            }}
          >
            Cancel {order.itemSku}
          </button>
        </div>
      ) : null}
    </li>
  );
}

/**
 * Render the list of orders with keyboard-accessible transition actions.
 */
export function OrderList({
  orders,
  busyOrderId,
  onConfirm,
  onCancel,
}: OrderListProps): JSX.Element {
  if (orders.length === 0) {
    return (
      <p data-testid="empty-orders" style={{ color: "#374151" }}>
        No orders yet. Create an order above to begin.
      </p>
    );
  }
  return (
    <ul
      aria-label="Orders"
      style={{ listStyle: "none", padding: 0, display: "grid", gap: "0.75rem" }}
    >
      {orders.map((order) => (
        <OrderRow
          key={order.id}
          order={order}
          isBusy={busyOrderId === order.id}
          onConfirm={onConfirm}
          onCancel={onCancel}
        />
      ))}
    </ul>
  );
}
