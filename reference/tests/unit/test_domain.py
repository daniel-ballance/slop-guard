"""Pure domain tests covering pricing, rounding, immutability, frozendict, and transitions."""

import pytest
from pydantic import ValidationError

from refsvc.domain import (
    Order,
    OrderCreate,
    OrderLine,
    OrderStatus,
    OrderTransitionError,
    apply_discount,
    compute_order_total,
    transition_order,
)


def test_order_create_validates_frozendict_and_rejects_extra_fields():
    payload = OrderCreate(
        customer_id="cust-1",
        lines=(OrderLine(sku="SKU-1", quantity=2, unit_price_cents=1500),),
        discount_bps=1000,
        metadata=frozendict({"channel": "web"}),
    )
    assert payload.metadata == frozendict({"channel": "web"})
    round_trip = OrderCreate.model_validate_json(payload.model_dump_json())
    assert round_trip == payload

    with pytest.raises(ValidationError):
        OrderCreate.model_validate(
            {
                "customer_id": "cust-1",
                "lines": [{"sku": "SKU-1", "quantity": 1, "unit_price_cents": 100}],
                "unexpected": "boom",
            }
        )


def test_order_create_rejects_blank_customer_and_strict_coercion():
    with pytest.raises(ValidationError):
        OrderCreate(
            customer_id="   ",
            lines=(OrderLine(sku="SKU-1", quantity=1, unit_price_cents=100),),
        )
    with pytest.raises(ValidationError):
        OrderLine.model_validate({"sku": "SKU-1", "quantity": "2", "unit_price_cents": 100})


def test_apply_discount_and_compute_order_total_bounds_and_integer_rounding():
    assert apply_discount(0, 0) == 0
    assert apply_discount(10_000, 0) == 10_000
    assert apply_discount(10_000, 2500) == 7_500
    assert apply_discount(10_000, 10_000) == 0
    assert apply_discount(1, 5000) == 1
    assert isinstance(apply_discount(1, 5000), int)

    subtotal, total = compute_order_total(
        (
            OrderLine(sku="A", quantity=2, unit_price_cents=500),
            OrderLine(sku="B", quantity=1, unit_price_cents=1000),
        ),
        discount_bps=1000,
        tax_bps=1000,
    )
    assert subtotal == 2000
    assert total == 1980

    sub_edge, total_edge = compute_order_total(
        (OrderLine(sku="EDGE", quantity=1, unit_price_cents=1),),
        discount_bps=0,
        tax_bps=5000,
    )
    assert sub_edge == 1
    assert total_edge == 1
    assert isinstance(total_edge, int)

    sub_max_tax, total_max_tax = compute_order_total(
        (OrderLine(sku="MAX", quantity=1, unit_price_cents=250),),
        discount_bps=0,
        tax_bps=10_000,
    )
    assert sub_max_tax == 250
    assert total_max_tax == 500

    sub_zero_tax, total_zero_tax = compute_order_total(
        (OrderLine(sku="ZERO", quantity=1, unit_price_cents=250),),
        discount_bps=0,
        tax_bps=0,
    )
    assert sub_zero_tax == 250
    assert total_zero_tax == 250

    with pytest.raises(ValueError, match="non-negative"):
        apply_discount(-1, 0)
    with pytest.raises(ValueError, match="discount_bps"):
        apply_discount(100, -1)
    with pytest.raises(ValueError, match="discount_bps"):
        apply_discount(100, 10_001)
    with pytest.raises(ValueError, match="tax_bps"):
        compute_order_total(
            (OrderLine(sku="A", quantity=1, unit_price_cents=100),),
            discount_bps=0,
            tax_bps=-1,
        )
    with pytest.raises(ValueError, match="tax_bps"):
        compute_order_total(
            (OrderLine(sku="A", quantity=1, unit_price_cents=100),),
            discount_bps=0,
            tax_bps=10_001,
        )


def test_order_state_transitions_and_version_increment():
    order = Order(
        id=1,
        customer_id="cust-1",
        status=OrderStatus.DRAFT,
        subtotal_cents=1000,
        discount_bps=0,
        tax_bps=800,
        total_cents=1080,
        version=1,
        lines=(OrderLine(sku="A", quantity=1, unit_price_cents=1000),),
    )
    confirmed = transition_order(order, OrderStatus.CONFIRMED)
    assert confirmed.status == OrderStatus.CONFIRMED
    assert confirmed.version == 2
    paid = transition_order(confirmed, OrderStatus.PAID)
    assert paid.status == OrderStatus.PAID
    assert paid.version == 3

    cancelled = transition_order(order, OrderStatus.CANCELLED)
    assert cancelled.status == OrderStatus.CANCELLED
    assert cancelled.version == 2

    with pytest.raises(OrderTransitionError):
        transition_order(order, OrderStatus.PAID)
    with pytest.raises(OrderTransitionError):
        transition_order(paid, OrderStatus.CANCELLED)
    with pytest.raises(OrderTransitionError):
        transition_order(cancelled, OrderStatus.CONFIRMED)
