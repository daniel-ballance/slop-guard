/**
 * Order Desk React 19 UI with zero raw useEffect calls, Suspense data loading, and accessible landmarks.
 */

import { Suspense, use, useRef, useState, type JSX } from "react";
import type { CreateOrderInput, OrderRecord } from "../../domain/order.ts";
import type { OrderApiClient } from "./api-client.ts";
import { OrderForm } from "./components/OrderForm.tsx";
import { OrderList } from "./components/OrderList.tsx";
import { useFocusAlert } from "./hooks/useFocusAlert.ts";

export interface AppProps {
  readonly client: OrderApiClient;
  readonly initialOrdersPromise: Promise<readonly OrderRecord[]>;
}

function ErrorAlert(props: { readonly message: string | null }): JSX.Element | null {
  const alertRef = useRef<HTMLDivElement | null>(null);
  useFocusAlert(alertRef, props.message);
  if (props.message === null) {
    return null;
  }
  return (
    <div
      ref={alertRef}
      tabIndex={-1}
      role="alert"
      style={{
        background: "#fee2e2",
        color: "#7f1d1d",
        padding: "0.75rem",
        borderRadius: "0.375rem",
      }}
    >
      {props.message}
    </div>
  );
}

async function runOrderAction(
  client: OrderApiClient,
  orderId: string,
  action: "confirm" | "cancel",
): Promise<OrderRecord> {
  return action === "confirm" ? client.confirmOrder(orderId) : client.cancelOrder(orderId);
}

function formatError(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

function OrderWorkspace({ client, initialOrdersPromise }: AppProps): JSX.Element {
  const initialOrders = use(initialOrdersPromise);
  const [orders, setOrders] = useState<readonly OrderRecord[]>(initialOrders);
  const [submitting, setSubmitting] = useState(false);
  const [busyOrderId, setBusyOrderId] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const handleCreate = async (input: CreateOrderInput): Promise<boolean> => {
    setSubmitting(true);
    setErrorMessage(null);
    let createdOk = false;
    try {
      const created = await client.createOrder(input);
      setOrders((prev) => [created, ...prev]);
      createdOk = true;
    } catch (error: unknown) {
      setErrorMessage(formatError(error, "Failed to create order."));
    }
    setSubmitting(false);
    return createdOk;
  };

  const handleTransition = async (orderId: string, action: "confirm" | "cancel"): Promise<void> => {
    setBusyOrderId(orderId);
    setErrorMessage(null);
    try {
      const updated = await runOrderAction(client, orderId, action);
      setOrders((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
    } catch (error: unknown) {
      setErrorMessage(formatError(error, `Failed to ${action} order.`));
    }
    setBusyOrderId(null);
  };

  return (
    <div style={{ display: "grid", gap: "1.5rem" }}>
      <ErrorAlert message={errorMessage} />
      <section aria-labelledby="new-order-heading">
        <h2 id="new-order-heading">New Order</h2>
        <OrderForm busy={submitting} onSubmitOrder={handleCreate} />
      </section>
      <section aria-labelledby="orders-heading">
        <h2 id="orders-heading">Orders ({String(orders.length)})</h2>
        <OrderList
          orders={orders}
          busyOrderId={busyOrderId}
          onConfirm={(id) => handleTransition(id, "confirm")}
          onCancel={(id) => handleTransition(id, "cancel")}
        />
      </section>
    </div>
  );
}

/**
 * Root Order Desk application component wrapped in semantic landmarks and Suspense fallback.
 */
export function App({ client, initialOrdersPromise }: AppProps): JSX.Element {
  return (
    <div
      style={{
        fontFamily: "system-ui, sans-serif",
        maxWidth: "48rem",
        margin: "0 auto",
        padding: "1.5rem",
        color: "#111827",
        background: "#ffffff",
      }}
    >
      <header style={{ marginBottom: "1.5rem" }}>
        <h1>Order Desk</h1>
        <p style={{ color: "#374151", margin: 0 }}>
          High-trust TypeScript 7 &amp; React 19 reference service.
        </p>
      </header>
      <main>
        <Suspense fallback={<output>Loading orders...</output>}>
          <OrderWorkspace client={client} initialOrdersPromise={initialOrdersPromise} />
        </Suspense>
      </main>
    </div>
  );
}
