"""Tax quote clients using httpx2 with explicit timeout enforcement."""

from urllib.parse import quote

import httpx2
from pydantic import BaseModel, ConfigDict, Field

from refsvc.config import Settings
from refsvc.telemetry import get_tracer

_TRACER = get_tracer("refsvc.clients.tax")


class _TaxQuoteResponse(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    tax_bps: int = Field(ge=0, le=10_000)


class StaticTaxQuoteClient:
    """Deterministic fallback tax client for local/offline operation."""

    def __init__(self, tax_bps: int) -> None:
        self._tax_bps = tax_bps

    async def quote_tax_bps(self, customer_id: str) -> int:
        """Return configured basis-point tax rate."""
        with _TRACER.start_as_current_span("clients.tax.static") as span:
            span.set_attribute("customer_id", customer_id)
            return self._tax_bps


class HttpTaxQuoteClient:
    """Async httpx2 client fetching tax quotes with strict timeout and validation."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx2.AsyncClient(
            base_url=settings.tax_service_url,
            timeout=httpx2.Timeout(settings.http_timeout_seconds),
            transport=transport,
        )

    async def quote_tax_bps(self, customer_id: str) -> int:
        """Fetch and validate basis-point tax quote for a customer."""
        with _TRACER.start_as_current_span("clients.tax.http"):
            encoded_customer = quote(customer_id, safe="")
            response = await self._client.get(f"/tax/{encoded_customer}")
            response.raise_for_status()
            parsed = _TaxQuoteResponse.model_validate_json(response.content)
            return parsed.tax_bps

    async def aclose(self) -> None:
        """Close the underlying httpx2 connection pool."""
        await self._client.aclose()
