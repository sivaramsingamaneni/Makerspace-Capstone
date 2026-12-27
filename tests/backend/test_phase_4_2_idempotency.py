"""Focused unit tests for Phase 4.2 canonical Decimal, revision, and fingerprint helpers."""

from decimal import Decimal

import pytest
from app.services.errors import ValidationError
from app.services.idempotency import (
    compute_request_hash,
    format_decimal_3,
    normalize_decimal_3,
    parse_revision,
)


def test_decimal_normalization_3_places_and_rejects_excess_precision() -> None:
    assert format_decimal_3(Decimal(10)) == "10.000"
    assert format_decimal_3(Decimal("10.5")) == "10.500"
    assert format_decimal_3(Decimal("10.500")) == "10.500"
    assert normalize_decimal_3(Decimal("0.001")) == Decimal("0.001")

    with pytest.raises(ValidationError, match="at most 3 decimal places"):
        normalize_decimal_3(Decimal("1.2345"))
    with pytest.raises(ValidationError, match="finite"):
        normalize_decimal_3(Decimal("NaN"))


def test_parse_revision_validation() -> None:
    assert parse_revision(0) == 0
    assert parse_revision("42") == 42
    assert parse_revision(" 7 ") == 7

    for bad in (-1, "-1", "1.5", "", "   ", True, False):
        with pytest.raises(ValidationError):
            parse_revision(bad)  # type: ignore[arg-type]


def test_canonical_request_hash_matches_equivalent_decimals() -> None:
    h1 = compute_request_hash({"quantity": format_decimal_3(Decimal("10.5")), "reason": "PO"})
    h2 = compute_request_hash({"quantity": format_decimal_3(Decimal("10.500")), "reason": "PO"})
    h3 = compute_request_hash({"quantity": format_decimal_3(Decimal("10.6")), "reason": "PO"})
    assert h1 == h2
    assert h1 != h3
