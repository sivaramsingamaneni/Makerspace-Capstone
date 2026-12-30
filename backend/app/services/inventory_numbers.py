"""Exact quantities representable in the inventory NUMERIC(14,3) columns."""

from decimal import Context, Decimal

from app.services.errors import ValidationError

MAX_INVENTORY_QUANTITY = Decimal("99999999999.999")
_THREE_PLACES = Decimal("0.001")


def normalize_inventory_quantity(value: Decimal, *, field: str = "quantity") -> Decimal:
    """Check significant fractional places without rounding the input coefficient."""
    if not value.is_finite():
        raise ValidationError(f"{field} must be a finite decimal number.")
    if value.is_zero():
        return Decimal("0.000").copy_sign(value)
    if value.copy_abs() > MAX_INVENTORY_QUANTITY:
        raise ValidationError(
            f"{field} must be between -{MAX_INVENTORY_QUANTITY} and {MAX_INVENTORY_QUANTITY}."
        )

    digits = value.as_tuple().digits
    excess = -value.as_tuple().exponent - 3
    if excess > 0 and (excess >= len(digits) or any(digits[-excess:])):
        raise ValidationError(f"{field} supports at most 3 decimal places.")
    return value.quantize(_THREE_PLACES, context=Context(prec=14))
