/**
 * Browser entrypoint mounting the React 19 Order Desk application.
 */

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App.tsx";
import { createOrderApiClient } from "./api-client.ts";

const rootEl = document.getElementById("root");
if (rootEl === null) {
  throw new Error("Root element #root was not found in document.");
}

const client = createOrderApiClient();
const initialOrdersPromise = client.listOrders();

createRoot(rootEl).render(
  <StrictMode>
    <App client={client} initialOrdersPromise={initialOrdersPromise} />
  </StrictMode>,
);
