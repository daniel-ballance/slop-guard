"""Hypothesis property and stateful machine tests for pure domain invariants."""

import pytest
from hypothesis import given
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from refsvc.domain import (
    Order,
    OrderLine,
    OrderStatus,
    OrderTransitionError,
    apply_discount,
    compute_order_total,
    transition_order,
)

LINE_STRATEGY = st.builds(
    OrderLine,
    sku=st.text(min_size=1, max_size=16),
    quantity=st.integers(min_value=1, max_value=500),
    unit_price_cents=st.integers(min_value=0, max_value=1_000_000),
)


@pytest.mark.property
@given(
    amount=st.integers(min_value=0, max_value=10_000_000),
    discount_bps=st.integers(min_value=0, max_value=10_000),
)
def test_discount_is_bounded_and_monotonic(amount: int, discount_bps: int):
    discounted = apply_discount(amount, discount_bps)
    assert 0 <= discounted <= amount
    if discount_bps > 0:
        assert discounted <= apply_discount(amount, discount_bps - 1)


@pytest.mark.property
@given(
    lines=st.lists(LINE_STRATEGY, min_size=1, max_size=20).map(tuple),
    discount_bps=st.integers(min_value=0, max_value=10_000),
    tax_bps=st.integers(min_value=0, max_value=10_000),
)
def test_order_total_never_negative_and_never_exceeds_max_taxed_subtotal(
    lines: tuple[OrderLine, ...],
    discount_bps: int,
    tax_bps: int,
):
    subtotal, total = compute_order_total(lines, discount_bps, tax_bps)
    assert subtotal >= 0
    assert total >= 0
    assert total <= subtotal * 2


class OrderLifecycleMachine(RuleBasedStateMachine):
    """Stateful model verifying terminal states never reopen and valid paths succeed."""

    def __init__(self) -> None:
        super().__init__()
        self.order = Order(
            id=1,
            customer_id="cust-stateful",
            status=OrderStatus.DRAFT,
            subtotal_cents=500,
            discount_bps=0,
            tax_bps=800,
            total_cents=540,
            lines=(OrderLine(sku="SKU-1", quantity=1, unit_price_cents=500),),
        )
        self.terminal_reached = False

    @rule(next_status=st.sampled_from(list(OrderStatus)))
    def attempt_transition(self, next_status: OrderStatus) -> None:
        valid_pairs = {
            (OrderStatus.DRAFT, OrderStatus.CONFIRMED),
            (OrderStatus.DRAFT, OrderStatus.CANCELLED),
            (OrderStatus.CONFIRMED, OrderStatus.PAID),
            (OrderStatus.CONFIRMED, OrderStatus.CANCELLED),
        }
        if (self.order.status, next_status) in valid_pairs:
            self.order = transition_order(self.order, next_status)
            if self.order.status in {OrderStatus.PAID, OrderStatus.CANCELLED}:
                self.terminal_reached = True
        else:
            with pytest.raises(OrderTransitionError):
                transition_order(self.order, next_status)

    @invariant()
    def terminal_states_remain_terminal(self) -> None:
        if self.terminal_reached:
            assert self.order.status in {OrderStatus.PAID, OrderStatus.CANCELLED}


TestOrderLifecycle = OrderLifecycleMachine.TestCase
