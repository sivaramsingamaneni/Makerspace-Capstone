"""Focused unit tests for Step 40.12 Phase 4.1 hardening (INV-001, INV-003, INV-004)."""

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from app.core.permissions import PERM_INVENTORY_BROWSE
from app.schemas.workflows import CatalogCategoryResponse, CatalogResourceResponse
from app.services.errors import ConflictError
from app.services.guards import assert_asset_bookable, require_active_resource


def test_assert_asset_bookable_rejects_damaged_and_unusable_condition() -> None:
    now = datetime.now(UTC)
    end = now + timedelta(hours=1)

    for bad_cond in ("damaged", "unusable"):
        asset = SimpleNamespace(
            id=uuid.uuid4(),
            is_bookable=True,
            usage_mode="onsite_only",
            status="available",
            condition=bad_cond,
            max_booking_duration_minutes=120,
        )
        with pytest.raises(ConflictError, match="condition"):
            assert_asset_bookable(asset, start_time=now, end_time=end)


def test_require_active_resource_rejects_inactive_resource() -> None:
    active_res = SimpleNamespace(id=uuid.uuid4(), is_active=True)
    inactive_res = SimpleNamespace(id=uuid.uuid4(), is_active=False)

    require_active_resource(active_res)
    with pytest.raises(ConflictError, match="inactive"):
        require_active_resource(inactive_res)


def test_catalog_schemas_omit_sensitive_and_admin_fields() -> None:
    res_fields = set(CatalogResourceResponse.model_fields.keys())
    for forbidden in (
        "sku",
        "location",
        "on_hand_qty",
        "reserved_qty",
        "allocated_qty",
        "unavailable_qty",
        "low_stock_threshold",
        "is_active",
        "created_at",
        "updated_at",
    ):
        assert forbidden not in res_fields

    cat_fields = set(CatalogCategoryResponse.model_fields.keys())
    assert "is_active" not in cat_fields
    assert "created_at" not in cat_fields
    assert "updated_at" not in cat_fields
    assert PERM_INVENTORY_BROWSE == "inventory.browse"
