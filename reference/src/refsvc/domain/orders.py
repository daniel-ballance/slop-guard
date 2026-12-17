"""Pure immutable order domain models and invariants."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, field_validator

MAX_BPS = 10_000


class OrderStatus(StrEnum):
    """Finite order lifecycle states."""

    DRAFT = "draft"
    CONFIRMED = "confirmed"
    PAID = "paid"
    CANCELLED = "cancelled"


ALLOWED_TRANSITIONS: frozendict[OrderStatus, frozenset[OrderStatus]] = frozendict(
    {
        OrderStatus.DRAFT: frozenset({OrderStatus.CONFIRMED, OrderStatus.CANCELLED}),
        OrderStatus.CONFIRMED: frozenset({OrderStatus.PAID, OrderStatus.CANCELLED}),
        OrderStatus.PAID: frozenset(),
        OrderStatus.CANCELLED: frozenset(),
    }
)


class OrderTransitionError(ValueError):
    """Raised when an invalid order state transition is attempted."""


class OrderLine(BaseModel):
    """Immutable line item priced in integer minor currency units (cents)."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    sku: str = Field(min_length=1, max_length=64)
    quantity: int = Field(gt=0, le=10_000)
    unit_price_cents: int = Field(ge=0, le=100_000_000)


class OrderCreate(BaseModel):
    """Validated inbound payload for creating a new order."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    customer_id: StrictStr = Field(min_length=1, max_length=64)
    lines: tuple[OrderLine, ...] = Field(min_length=1, max_length=100)
    discount_bps: StrictInt = Field(default=0, ge=0, le=10_000)
    metadata: frozendict[StrictStr, StrictStr] = Field(default_factory=frozendict)

    @field_validator("customer_id")
    @classmethod
    def _reject_blank_customer(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            msg = "customer_id must not be blank"
            raise ValueError(msg)
        return stripped


class Order(BaseModel):
    """Immutable persisted order projection."""

    model_config = ConfigDict(frozen=True, extra="forbid", from_attributes=True)

    id: int
    customer_id: str
    status: OrderStatus
    subtotal_cents: int = Field(ge=0)
    discount_bps: int = Field(ge=0, le=10_000)
    tax_bps: int = Field(ge=0, le=10_000)
    total_cents: int = Field(ge=0)
    version: int = Field(default=1, ge=1)
    lines: tuple[OrderLine, ...]


def apply_discount(amount_cents: int, discount_bps: int) -> int:
    """Apply a basis-point discount cleanly with non-negative integer arithmetic."""
    if amount_cents < 0:
        msg = "amount_cents must be non-negative"
        raise ValueError(msg)
    if not 0 <= discount_bps <= MAX_BPS:
        msg = "discount_bps must be between 0 and 10000"
        raise ValueError(msg)
    discount = (amount_cents * discount_bps) // MAX_BPS
    return amount_cents - discount


def compute_order_total(
    lines: tuple[OrderLine, ...],
    discount_bps: int,
    tax_bps: int,
) -> tuple[int, int]:
    """Return (subtotal_cents, total_cents) after discount and basis-point tax."""
    if not 0 <= tax_bps <= MAX_BPS:
        msg = "tax_bps must be between 0 and 10000"
        raise ValueError(msg)
    subtotal = sum(line.quantity * line.unit_price_cents for line in lines)
    discounted = apply_discount(subtotal, discount_bps)
    tax = (discounted * tax_bps) // MAX_BPS
    return subtotal, discounted + tax


def transition_order(order: Order, target: OrderStatus) -> Order:
    """Return a new Order in target status if the transition is permitted."""
    allowed = ALLOWED_TRANSITIONS[order.status]
    if target not in allowed:
        msg = f"Cannot transition order {order.id} from {order.status} to {target}"
        raise OrderTransitionError(msg)
    return order.model_copy(update={"status": target, "version": order.version + 1})
