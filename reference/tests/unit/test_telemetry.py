"""Vendor-neutral OTel + Logfire capfire positive-control scrubbing and service span tests."""

from logfire.testing import CaptureLogfire
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from refsvc.clients import StaticTaxQuoteClient
from refsvc.config import Settings
from refsvc.domain import Order, OrderCreate, OrderLine, OrderStatus
from refsvc.services import OrderService
from refsvc.telemetry import configure_telemetry, get_logger


class _StubOrderRepo:
    async def ping(self) -> bool:
        return True

    async def create(
        self,
        payload: OrderCreate,
        *,
        subtotal_cents: int,
        tax_bps: int,
        total_cents: int,
    ) -> Order:
        return Order(
            id=1,
            customer_id=payload.customer_id,
            status=OrderStatus.DRAFT,
            subtotal_cents=subtotal_cents,
            discount_bps=payload.discount_bps,
            tax_bps=tax_bps,
            total_cents=total_cents,
            version=1,
            lines=payload.lines,
        )

    async def get(self, order_id: int) -> Order | None:
        _ = order_id
        return None

    async def compare_and_swap_status(
        self,
        order_id: int,
        *,
        expected_status: OrderStatus,
        expected_version: int,
        new_status: OrderStatus,
    ) -> Order | None:
        _ = (order_id, expected_status, expected_version, new_status)
        return None


async def test_positive_control_telemetry_scrubs_secrets_and_emails(capfire: CaptureLogfire):
    canary_value = "canary-value-alpha-98765"
    canary_email = "alice.canary@example.com"
    control_value = "benign-control-channel"

    payload = OrderCreate(
        customer_id=canary_email,
        lines=(OrderLine(sku="SKU-1", quantity=1, unit_price_cents=100),),
        metadata=frozendict({"api_key": canary_value, "channel": control_value}),
    )
    service = OrderService(repo=_StubOrderRepo(), tax_client=StaticTaxQuoteClient(800))

    configure_telemetry(
        Settings(),
        additional_span_processors=[SimpleSpanProcessor(capfire.exporter)],
        scrubbing=False,
    )
    await service.create_order(payload)
    unscrubbed = str(capfire.exporter.exported_spans_as_dict())
    assert canary_value in unscrubbed
    assert canary_email in unscrubbed

    capfire.exporter.clear()
    configure_telemetry(
        Settings(),
        additional_span_processors=[SimpleSpanProcessor(capfire.exporter)],
        scrubbing=True,
    )
    await service.create_order(payload)
    get_logger("refsvc.test").info("bridged stdlib event")

    scrubbed = str(capfire.exporter.exported_spans_as_dict())
    assert control_value in scrubbed
    assert canary_value not in scrubbed
    assert canary_email not in scrubbed
    assert "[Scrubbed" in scrubbed
    assert "bridged stdlib event" in scrubbed


async def test_service_emits_vendor_neutral_otel_spans_to_in_memory_exporter():
    exporter = InMemorySpanExporter()
    configure_telemetry(
        Settings(),
        additional_span_processors=[SimpleSpanProcessor(exporter)],
        scrubbing=True,
    )
    service = OrderService(repo=_StubOrderRepo(), tax_client=StaticTaxQuoteClient(800))
    await service.create_order(
        OrderCreate(
            customer_id="cust-otel",
            lines=(OrderLine(sku="SKU-2", quantity=2, unit_price_cents=300),),
        )
    )

    span_names = {span.name for span in exporter.get_finished_spans()}
    assert "service.orders.create" in span_names
    assert "clients.tax.static" in span_names
