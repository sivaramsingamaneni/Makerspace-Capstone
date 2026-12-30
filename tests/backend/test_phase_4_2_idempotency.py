"""Focused unit tests for Phase 4.2 canonical Decimal, revision, and fingerprint helpers."""

from decimal import Decimal
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from app.services.errors import ConflictError, ValidationError
from app.services.idempotency import (
    _movement_key_candidates,
    compute_request_hash,
    format_decimal_3,
    normalize_decimal_3,
    parse_revision,
    reject_legacy_inventory_duplicate,
    resolve_idempotency_key,
)
from app.services.inventory import format_idempotency_key
from sqlalchemy.dialects import postgresql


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


@pytest.mark.parametrize(
    ("headers", "body", "expected"),
    [
        ([" Key "], None, "Key"),
        (None, " Key ", "Key"),
        (["Key "], " Key", "Key"),
        (["x" * 128], None, "x" * 128),
        (None, "x" * 128, "x" * 128),
    ],
)
def test_resolve_inventory_key(headers, body, expected):
    assert resolve_idempotency_key(headers, body) == expected


@pytest.mark.parametrize(
    ("operation", "kind", "variants"),
    [
        (
            "stock_receipt",
            "stock_receipt",
            ("", "123456789abc:", "123456789abc00000000000000000000:"),
        ),
        (
            "stock_adjustment",
            "loss_write_off",
            ("", "123456789abc:", "123456789abc00000000000000000000:"),
        ),
        (
            "asset_register",
            "stock_receipt",
            (
                "",
                "123456789abc:",
                "123456789abc00000000000000000000:",
                "asset_register:123456789abc:",
                "asset_register:123456789abc00000000000000000000:",
            ),
        ),
        (
            "asset_retire",
            "retirement_disposal",
            ("", "123456789abc:", "123456789abc00000000000000000000:"),
        ),
        (
            "physical_count",
            "consumable_adjustment",
            (
                "physical_count:123456789abc:",
                "physical_count:123456789abc00000000000000000000:",
            ),
        ),
    ],
)
def test_inventory_movement_key_formats(operation, kind, variants):
    actor = UUID("12345678-9abc-0000-0000-000000000000")
    assert _movement_key_candidates(operation, actor, "Key")[kind] == {
        f"{kind}:{prefix}Key" for prefix in variants
    }
    assert not _movement_key_candidates(operation, actor, "x" * 128)[kind]


def test_full_uuid_candidates_isolate_shared_12_char_prefix() -> None:
    actor_a = UUID("12345678-9abc-0000-0000-000000000001")
    actor_b = UUID("12345678-9abc-0000-0000-000000000002")
    assert actor_a.hex[:12] == actor_b.hex[:12]

    for operation, kind, expected_new_prefix in (
        ("stock_receipt", "stock_receipt", f"stock_receipt:{actor_a.hex}:"),
        ("stock_adjustment", "consumable_adjustment", f"consumable_adjustment:{actor_a.hex}:"),
        ("stock_adjustment", "admin_correction", f"admin_correction:{actor_a.hex}:"),
        ("stock_adjustment", "loss_write_off", f"loss_write_off:{actor_a.hex}:"),
        (
            "physical_count",
            "consumable_adjustment",
            f"consumable_adjustment:physical_count:{actor_a.hex}:",
        ),
        (
            "physical_count",
            "admin_correction",
            f"admin_correction:physical_count:{actor_a.hex}:",
        ),
        (
            "asset_register",
            "stock_receipt",
            f"stock_receipt:asset_register:{actor_a.hex}:",
        ),
        ("asset_retire", "retirement_disposal", f"retirement_disposal:{actor_a.hex}:"),
    ):
        cand_a = _movement_key_candidates(operation, actor_a, "same-key")[kind]
        cand_b = _movement_key_candidates(operation, actor_b, "same-key")[kind]
        key_a = f"{expected_new_prefix}same-key"
        key_b = key_a.replace(actor_a.hex, actor_b.hex)
        assert key_a in cand_a
        assert key_b in cand_b
        assert key_a not in cand_b
        assert key_b not in cand_a


def test_operation_namespace_separation() -> None:
    actor = UUID("12345678-9abc-0000-0000-000000000001")
    receipt_keys = _movement_key_candidates("stock_receipt", actor, "k")["stock_receipt"]
    register_keys = _movement_key_candidates("asset_register", actor, "k")["stock_receipt"]
    assert f"stock_receipt:asset_register:{actor.hex}:k" in register_keys
    assert f"stock_receipt:asset_register:{actor.hex}:k" not in receipt_keys

    adj_keys = _movement_key_candidates("stock_adjustment", actor, "k")["consumable_adjustment"]
    pc_keys = _movement_key_candidates("physical_count", actor, "k")["consumable_adjustment"]
    assert f"consumable_adjustment:physical_count:{actor.hex}:k" in pc_keys
    assert f"consumable_adjustment:physical_count:{actor.hex}:k" not in adj_keys
    assert adj_keys.isdisjoint(pc_keys)


@pytest.mark.parametrize(
    ("operation", "kind", "full_prefix_template"),
    [
        ("stock_receipt", "stock_receipt", "stock_receipt:{hex}:"),
        ("stock_adjustment", "consumable_adjustment", "consumable_adjustment:{hex}:"),
        (
            "physical_count",
            "consumable_adjustment",
            "consumable_adjustment:physical_count:{hex}:",
        ),
        ("asset_register", "stock_receipt", "stock_receipt:asset_register:{hex}:"),
        ("asset_retire", "retirement_disposal", "retirement_disposal:{hex}:"),
    ],
)
def test_movement_key_100_char_boundary_and_overflow(
    operation: str, kind: str, full_prefix_template: str
) -> None:
    actor = UUID("12345678-9abc-0000-0000-000000000001")
    full_prefix = full_prefix_template.format(hex=actor.hex)
    remaining = 100 - len(full_prefix)
    assert remaining > 0

    exact_raw = "k" * remaining
    exact_full = f"{full_prefix}{exact_raw}"
    assert len(exact_full) == 100
    assert exact_full in _movement_key_candidates(operation, actor, exact_raw)[kind]

    overflow_raw = "k" * (remaining + 1)
    overflow_full = f"{full_prefix}{overflow_raw}"
    assert len(overflow_full) == 101
    cands = _movement_key_candidates(operation, actor, overflow_raw)[kind]
    assert overflow_full not in cands
    assert all(len(item) <= 100 for item in cands)


def test_delimiter_containing_opaque_keys_and_namespace_ambiguity() -> None:
    actor = UUID("12345678-9abc-0000-0000-000000000001")
    raw_with_prefix = f"stock_receipt:{actor.hex}:opaque"
    # format_idempotency_key avoids double-prefixing when key starts with "{op}:".
    assert format_idempotency_key("stock_receipt", raw_with_prefix) == raw_with_prefix
    assert (
        format_idempotency_key(
            "stock_receipt",
            format_idempotency_key(f"stock_receipt:{actor.hex}", "a:b:c"),
        )
        == f"stock_receipt:{actor.hex}:a:b:c"
    )
    # Historical unscoped lookup overlaps a namespace-shaped client key (conservative 409).
    register_cands = _movement_key_candidates(
        "asset_register", actor, f"asset_register:{actor.hex}:x"
    )["stock_receipt"]
    assert f"stock_receipt:asset_register:{actor.hex}:x" in register_cands


@pytest.mark.parametrize("evidence", ["none", "same", "other", "ambiguous"])
def test_legacy_evidence_requires_reconciliation(evidence):
    session = Mock()
    target_id = uuid4()
    rows = {
        "none": [],
        "same": [target_id],
        "other": [uuid4()],
        "ambiguous": [target_id, target_id],
    }
    session.execute.return_value.scalars.return_value.all.return_value = rows[evidence]

    def check():
        reject_legacy_inventory_duplicate(
            session,
            actor_id=uuid4(),
            operation="stock_receipt",
            idempotency_key="old-key",
            target_id=target_id,
        )

    if evidence == "none":
        check()
    else:
        with pytest.raises(ConflictError, match="Reconcile before retrying"):
            check()

    # Compile the actual correlated statement without opening a database connection.
    statement = session.execute.call_args.args[0]
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert "inventory_movements.actor_id =" in sql
    assert "FROM idempotency_records" in sql
    assert "FROM idempotency_records, inventory_movements" not in sql
