"""Universal SMT mathematical proofs (Z3) + Python differential correspondence over pricing math.

Unlike sampling (Hypothesis), Z3 proves unsatisfiability of the negated invariant over
ALL unbounded integers satisfying the domain preconditions, and the correspondence test
verifies the real Python implementation agrees with the Z3 arithmetic semantics on edge cases.
"""

from __future__ import annotations

import pytest
import z3

from refsvc.domain.orders import MAX_BPS, OrderLine, apply_discount, compute_order_total


def _z3_apply_discount(amount: z3.ArithRef, discount_bps: z3.ArithRef) -> z3.ArithRef:
    return amount - (amount * discount_bps) / MAX_BPS


def _z3_total(
    subtotal: z3.ArithRef,
    discount_bps: z3.ArithRef,
    tax_bps: z3.ArithRef,
) -> z3.ArithRef:
    discounted = _z3_apply_discount(subtotal, discount_bps)
    return discounted + (discounted * tax_bps) / MAX_BPS


def _assert_unsat(constraints: list[z3.BoolRef], description: str) -> None:
    solver = z3.Solver()
    solver.add(*constraints)
    result = solver.check()
    assert result == z3.unsat, f"Counterexample found for {description}: {solver.model()}"


@pytest.mark.formal
def test_z3_proves_discount_bounded_for_all_integers():
    amount = z3.Int("amount")
    discount_bps = z3.Int("discount_bps")
    discounted = _z3_apply_discount(amount, discount_bps)

    _assert_unsat(
        [
            amount >= 0,
            discount_bps >= 0,
            discount_bps <= MAX_BPS,
            z3.Or(discounted < 0, discounted > amount),
        ],
        "0 <= apply_discount(amount, discount_bps) <= amount",
    )


@pytest.mark.formal
def test_z3_proves_discount_monotonic_for_all_integers():
    amount = z3.Int("amount")
    d1 = z3.Int("d1")
    d2 = z3.Int("d2")

    _assert_unsat(
        [
            amount >= 0,
            d1 >= 0,
            d1 <= d2,
            d2 <= MAX_BPS,
            _z3_apply_discount(amount, d2) > _z3_apply_discount(amount, d1),
        ],
        "d1 <= d2 => apply_discount(amount, d2) <= apply_discount(amount, d1)",
    )


@pytest.mark.formal
def test_z3_proves_full_discount_yields_zero_total():
    subtotal = z3.Int("subtotal")
    tax_bps = z3.Int("tax_bps")
    total = _z3_total(subtotal, z3.IntVal(MAX_BPS), tax_bps)

    _assert_unsat(
        [
            subtotal >= 0,
            tax_bps >= 0,
            tax_bps <= MAX_BPS,
            total != 0,
        ],
        "discount_bps == 10000 => total == 0",
    )


@pytest.mark.formal
def test_z3_proves_total_never_negative_and_at_most_double_subtotal():
    subtotal = z3.Int("subtotal")
    discount_bps = z3.Int("discount_bps")
    tax_bps = z3.Int("tax_bps")
    total = _z3_total(subtotal, discount_bps, tax_bps)

    _assert_unsat(
        [
            subtotal >= 0,
            discount_bps >= 0,
            discount_bps <= MAX_BPS,
            tax_bps >= 0,
            tax_bps <= MAX_BPS,
            z3.Or(total < 0, total > subtotal * 2),
        ],
        "0 <= total <= 2 * subtotal",
    )


@pytest.mark.formal
@pytest.mark.parametrize(
    ("amount", "discount_bps", "tax_bps"),
    [
        (0, 0, 0),
        (1, 5000, 5000),
        (1, 9999, 9999),
        (999, 3333, 777),
        (2000, 1000, 1000),
        (7_654_321, 4321, 10_000),
        (100_000_000, 10_000, 10_000),
    ],
)
def test_python_pricing_matches_z3_integer_model_exactly(
    amount: int,
    discount_bps: int,
    tax_bps: int,
):
    z3_disc = z3.simplify(_z3_apply_discount(z3.IntVal(amount), z3.IntVal(discount_bps)))
    assert isinstance(z3_disc, z3.IntNumRef)
    assert apply_discount(amount, discount_bps) == z3_disc.as_long()

    z3_tot = z3.simplify(_z3_total(z3.IntVal(amount), z3.IntVal(discount_bps), z3.IntVal(tax_bps)))
    assert isinstance(z3_tot, z3.IntNumRef)
    subtotal, total = compute_order_total(
        (OrderLine(sku="CORR", quantity=1, unit_price_cents=amount),),
        discount_bps=discount_bps,
        tax_bps=tax_bps,
    )
    assert subtotal == amount
    assert total == z3_tot.as_long()
