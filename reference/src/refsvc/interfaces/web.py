"""Minimal self-hosted HTML console served directly by FastAPI (zero external CDN deps)."""

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

_INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>refsvc — Live Order Console</title>
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg'
    viewBox='0 0 16 16'%3E%3Crect width='16' height='16' rx='3' fill='%231d4ed8'/%3E
    %3Cpath d='M3 8l3 3 7-7' fill='none' stroke='white' stroke-width='2'/%3E%3C/svg%3E">
  <style>
    body {
      font-family: system-ui, sans-serif;
      margin: 2rem auto;
      max-width: 40rem;
      padding: 0 1rem;
    }
    form { display: grid; gap: 0.75rem; margin: 1.5rem 0; }
    label { display: grid; gap: 0.25rem; font-weight: 600; }
    input, button { font: inherit; padding: 0.5rem; }
    button { cursor: pointer; }
    output, section { display: block; margin-top: 1rem; padding: 0.75rem; border: 1px solid #ccc; }
  </style>
</head>
<body>
  <main>
    <h1>refsvc Live Order Console</h1>
    <output id="health-status" role="status">Health: checking...</output>
    <form id="order-form" novalidate>
      <label>Customer ID <input name="customer_id" value="web-cust-1" required></label>
      <label>SKU <input name="sku" value="WEB-1" required></label>
      <label>Quantity <input name="quantity" type="number" min="1" value="2" required></label>
      <label>
        Unit Price Cents
        <input name="unit_price_cents" type="number" min="0" value="500" required>
      </label>
      <button type="submit">Create Order</button>
    </form>
    <section id="order-result" aria-live="polite">No order submitted yet.</section>
  </main>
  <script>
    async function loadHealth() {
      const resp = await fetch("/health");
      const data = await resp.json();
      const label = resp.ok && data.ok ? "Health: ok" : "Health: error";
      document.getElementById("health-status").textContent = label;
    }
    document.getElementById("order-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const form = new FormData(event.currentTarget);
      const payload = {
        customer_id: String(form.get("customer_id")),
        lines: [{
          sku: String(form.get("sku")),
          quantity: Number(form.get("quantity")),
          unit_price_cents: Number(form.get("unit_price_cents"))
        }],
        discount_bps: 0
      };
      const resp = await fetch("/orders", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(payload)
      });
      const resultEl = document.getElementById("order-result");
      const body = await resp.json();
      if (!resp.ok) {
        resultEl.dataset.status = "error";
        resultEl.textContent = `Error (${resp.status}): invalid order request`;
        return;
      }
      resultEl.dataset.status = "ok";
      resultEl.dataset.orderId = String(body.id);
      resultEl.textContent =
        `Order #${body.id} — status: ${body.status} — total: ${body.total_cents} cents`;
    });
    loadHealth();
  </script>
</body>
</html>
"""


def build_web_router() -> APIRouter:
    """Serve the self-hosted HTML console for live Playwright/CDP browser verification."""
    router = APIRouter()

    @router.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def index() -> HTMLResponse:
        return HTMLResponse(content=_INDEX_HTML)

    return router
