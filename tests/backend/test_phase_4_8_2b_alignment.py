"""Focused DB-independent tests for Phase 4.8.2B (W03, W16, W13, student catalog)."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from app.api.deps import get_current_session, get_current_user
from app.core.database import get_db
from app.core.permissions import PERM_INVENTORY_MANAGE, PERM_INVENTORY_READ
from app.main import app
from app.models.catalog import Resource
from app.models.inventory import IdempotencyRecord
from app.schemas.reporting import LowStockItem
from app.schemas.workflows import (
    CatalogResourceResponse,
    CreateResourcePayload,
    InventoryResourceResponse,
    UpdateResourcePayload,
)
from app.services import resources as resources_mod
from app.services.auth import AuthService
from app.services.errors import ValidationError
from app.services.operational_intelligence import OperationalIntelligenceService
from app.services.resources import ResourceService, _stock_status_condition
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy.dialects import postgresql


def _compile_pg(expr) -> str:
    return str(expr.compile(dialect=postgresql.dialect()))


def _make_mock_client(db: MagicMock) -> TestClient:
    user = SimpleNamespace(id=uuid.uuid4(), email="mgr@example.edu", is_active=True)
    sess = SimpleNamespace(id=uuid.uuid4(), user_id=user.id, csrf_token_hash="unused")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_current_session] = lambda: sess
    # Disable CSRF dependency only for targeted payload/schema routing tests.
    from app.api.deps import require_csrf

    app.dependency_overrides[require_csrf] = lambda: None
    return TestClient(app)


def _clear_overrides() -> None:
    app.dependency_overrides.clear()


# --- W03: threshold & proven DB-non-null schema alignment ---


def test_w03_response_schemas_require_non_null_db_fields() -> None:
    now = datetime.now(UTC)
    base_res = {
        "id": uuid.uuid4(),
        "category_id": uuid.uuid4(),
        "name": "PLA",
        "sku": "PLA-1",
        "resource_type": "consumable",
        "usage_mode": "take_away",
        "unit_of_measure": "kg",
        "on_hand_qty": Decimal("1.000"),
        "reserved_qty": Decimal("0.000"),
        "allocated_qty": Decimal("0.000"),
        "unavailable_qty": Decimal("0.000"),
        "available_qty": Decimal("1.000"),
        "low_stock_threshold": Decimal("0.000"),
        "inventory_revision": "0",
        "requires_approval": True,
        "is_active": True,
        "created_at": now,
        "updated_at": now,
    }
    valid = InventoryResourceResponse.model_validate(base_res)
    assert valid.low_stock_threshold == Decimal("0.000")

    for field in ("low_stock_threshold", "sku", "created_at", "updated_at"):
        with pytest.raises(PydanticValidationError):
            InventoryResourceResponse.model_validate({**base_res, field: None})
        omitted = dict(base_res)
        omitted.pop(field)
        with pytest.raises(PydanticValidationError):
            InventoryResourceResponse.model_validate(omitted)

    base_low = {
        "id": uuid.uuid4(),
        "name": "PLA",
        "sku": "PLA-1",
        "resource_type": "consumable",
        "unit_of_measure": "kg",
        "on_hand_qty": Decimal("1.000"),
        "reserved_qty": Decimal("0.000"),
        "unavailable_qty": Decimal("0.000"),
        "available_qty": Decimal("1.000"),
        "low_stock_threshold": Decimal("2.000"),
    }
    assert LowStockItem.model_validate(base_low).sku == "PLA-1"
    with pytest.raises(PydanticValidationError):
        LowStockItem.model_validate({**base_low, "sku": None})
    with pytest.raises(PydanticValidationError):
        LowStockItem.model_validate({**base_low, "low_stock_threshold": None})


def test_w03_create_and_update_payload_nullability_and_zero() -> None:
    cat_id = uuid.uuid4()
    created = CreateResourcePayload(
        category_id=cat_id, sku="SKU-1", name="Item", resource_type="consumable"
    )
    assert created.low_stock_threshold == Decimal(0)
    assert (
        CreateResourcePayload(
            category_id=cat_id,
            sku="SKU-1",
            name="Item",
            resource_type="consumable",
            low_stock_threshold=Decimal(0),
        ).low_stock_threshold
        == Decimal(0)
    )
    with pytest.raises(PydanticValidationError):
        CreateResourcePayload.model_validate(
            {
                "category_id": str(cat_id),
                "sku": "SKU-1",
                "name": "Item",
                "resource_type": "consumable",
                "low_stock_threshold": None,
            }
        )

    omitted = UpdateResourcePayload.model_validate_json("{}")
    assert "low_stock_threshold" not in omitted.model_fields_set

    explicit_zero = UpdateResourcePayload.model_validate_json('{"low_stock_threshold": "0"}')
    assert "low_stock_threshold" in explicit_zero.model_fields_set
    assert explicit_zero.low_stock_threshold == Decimal(0)

    cleared_nullable = UpdateResourcePayload.model_validate_json(
        '{"description": null, "location": null}'
    )
    assert cleared_nullable.model_fields_set == {"description", "location"}
    assert cleared_nullable.description is None
    assert cleared_nullable.location is None

    with pytest.raises(PydanticValidationError):
        UpdateResourcePayload.model_validate_json('{"low_stock_threshold": null}')


def test_w03_openapi_schema_matches_validation_semantics() -> None:
    schemas = app.openapi()["components"]["schemas"]

    res_schema = schemas["InventoryResourceResponse"]
    for field in ("low_stock_threshold", "sku", "created_at", "updated_at"):
        assert field in res_schema["required"]
        prop = res_schema["properties"][field]
        assert prop.get("type") != "null"
        assert all(opt.get("type") != "null" for opt in prop.get("anyOf", []))

    low_schema = schemas["LowStockItem"]
    for field in ("sku", "low_stock_threshold"):
        assert field in low_schema["required"]
        prop = low_schema["properties"][field]
        assert prop.get("type") != "null"
        assert all(opt.get("type") != "null" for opt in prop.get("anyOf", []))

    upd_schema = schemas["UpdateResourcePayload"]
    assert "low_stock_threshold" not in upd_schema.get("required", [])
    upd_prop = upd_schema["properties"]["low_stock_threshold"]
    assert "default" not in upd_prop
    assert all(opt.get("type") != "null" for opt in upd_prop.get("anyOf", []))
    # Nullable metadata fields remain explicitly nullable.
    for nullable_field in ("description", "location"):
        assert any(
            opt.get("type") == "null"
            for opt in upd_schema["properties"][nullable_field].get("anyOf", [])
        )


def test_w03_http_validation_and_patch_omission_behavior() -> None:
    db = MagicMock()
    now = datetime.now(UTC)
    fake_res = SimpleNamespace(
        id=uuid.uuid4(),
        category_id=uuid.uuid4(),
        name="PLA",
        sku="PLA-1",
        description="Old",
        resource_type="consumable",
        usage_mode="take_away",
        unit_of_measure="kg",
        location="Shelf A",
        on_hand_qty=Decimal("5.000"),
        reserved_qty=Decimal("0.000"),
        allocated_qty=Decimal("0.000"),
        unavailable_qty=Decimal("0.000"),
        low_stock_threshold=Decimal("3.000"),
        inventory_revision=0,
        requires_approval=True,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    perms = {PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE}
    client = _make_mock_client(db)
    try:
        with (
            patch.object(
                AuthService,
                "get_user_roles_and_permissions",
                return_value=(["admin"], perms),
            ),
            patch.object(ResourceService, "create_resource") as mock_create,
            patch.object(
                ResourceService, "update_resource", return_value=fake_res
            ) as mock_update,
        ):
            r_create_null = client.post(
                "/api/v1/inventory/resources",
                json={
                    "category_id": str(fake_res.category_id),
                    "sku": "PLA-NULL",
                    "name": "Null Threshold",
                    "resource_type": "consumable",
                    "low_stock_threshold": None,
                },
            )
            assert r_create_null.status_code == 422
            assert r_create_null.json()["code"] == "VALIDATION_ERROR"
            assert isinstance(r_create_null.json()["detail"], list)
            mock_create.assert_not_called()

            r_patch_null = client.patch(
                f"/api/v1/inventory/resources/{fake_res.id}",
                json={"low_stock_threshold": None},
            )
            assert r_patch_null.status_code == 422
            assert r_patch_null.json()["code"] == "VALIDATION_ERROR"
            assert isinstance(r_patch_null.json()["detail"], list)
            mock_update.assert_not_called()

            r_patch_omit = client.patch(
                f"/api/v1/inventory/resources/{fake_res.id}",
                json={"name": "PLA Renamed"},
            )
            assert r_patch_omit.status_code == 200
            assert mock_update.call_args.kwargs["low_stock_threshold"] is None

            r_patch_zero = client.patch(
                f"/api/v1/inventory/resources/{fake_res.id}",
                json={"low_stock_threshold": "0"},
            )
            assert r_patch_zero.status_code == 200
            assert mock_update.call_args.kwargs["low_stock_threshold"] == Decimal(0)
    finally:
        _clear_overrides()


# --- W16: exclusive inventory classification vs inclusive replenishment ---


def test_w16_stock_status_classification_matrix() -> None:
    def classify(avail: Decimal, threshold: Decimal) -> str:
        if avail == 0:
            return "out_of_stock"
        if avail > 0 and avail <= threshold:
            return "low_stock"
        return "in_stock"

    cases = [
        # (available, threshold, expected_status)
        (Decimal(0), Decimal(2), "out_of_stock"),
        (Decimal(0), Decimal(0), "out_of_stock"),
        (Decimal("1.5"), Decimal(2), "low_stock"),
        (Decimal(2), Decimal(2), "low_stock"),
        (Decimal(3), Decimal(2), "in_stock"),
        (Decimal(1), Decimal(0), "in_stock"),
    ]
    for avail, thresh, expected in cases:
        assert classify(avail, thresh) == expected

    avail_expr = Resource.on_hand_qty - Resource.reserved_qty - Resource.unavailable_qty
    oos_sql = _compile_pg(_stock_status_condition("out_of_stock", avail_expr))
    low_sql = _compile_pg(_stock_status_condition("low_stock", avail_expr))
    in_sql = _compile_pg(_stock_status_condition("in_stock", avail_expr))
    assert "= %(param_1)s" in oos_sql
    assert "> %(param_1)s" in low_sql
    assert "<= resources.low_stock_threshold" in low_sql
    assert "IS NOT NULL" not in low_sql
    assert "> resources.low_stock_threshold" in in_sql


def test_w16_low_stock_only_reuses_exclusive_stock_status_predicate() -> None:
    def capture_where(**kwargs) -> tuple[str, str]:
        db = MagicMock()
        captured: list[str] = []

        def exec_side_effect(stmt):
            captured.append(_compile_pg(stmt))
            res = MagicMock()
            res.scalar_one.return_value = 0
            res.scalars.return_value.all.return_value = []
            return res

        db.execute.side_effect = exec_side_effect
        ResourceService.list_resources(db, **kwargs)
        return captured[0], captured[1]

    cnt_low_only, stmt_low_only = capture_where(low_stock_only=True)
    cnt_ss_low, stmt_ss_low = capture_where(stock_status="low_stock")
    assert cnt_low_only == cnt_ss_low
    assert stmt_low_only == stmt_ss_low
    assert "> %(param_1)s" in cnt_low_only
    assert "<= resources.low_stock_threshold" in cnt_low_only


def test_w16_dashboard_exclusive_and_replenishment_inclusive_preserved() -> None:
    from app.api.reports import get_dashboard_summary, get_low_stock_report

    # Dashboard summary: capture low_stock_count query (2nd execute) and out_of_stock (3rd)
    dash_sqls: list[str] = []
    db_dash = MagicMock()

    def exec_dash(stmt):
        dash_sqls.append(_compile_pg(stmt))
        r = MagicMock()
        if len(dash_sqls) == 1:
            r.one.return_value = (1, 0, 0, 0, 0, 0)
        elif len(dash_sqls) in (2, 3, 4, 5, 6):
            r.scalar_one.return_value = 0
        else:
            r.all.return_value = []
        return r

    db_dash.execute.side_effect = exec_dash
    get_dashboard_summary(upcoming_hours=48, _user=SimpleNamespace(id=uuid.uuid4()), db=db_dash)
    low_count_sql = dash_sqls[1]
    assert "resources.is_active IS true" in low_count_sql
    assert "> %(param_1)s" in low_count_sql
    assert "<= resources.low_stock_threshold" in low_count_sql
    assert "IS NOT NULL" not in low_count_sql
    assert "<= %(param_1)s" in dash_sqls[2]

    # /reports/low-stock preserves inclusive <= threshold (NO > 0 exclusion)
    low_sqls: list[str] = []
    db_low = MagicMock()

    def exec_low(stmt):
        low_sqls.append(_compile_pg(stmt))
        r = MagicMock()
        r.scalar_one.return_value = 0
        r.scalars.return_value.all.return_value = []
        return r

    db_low.execute.side_effect = exec_low
    get_low_stock_report(limit=20, offset=0, _user=SimpleNamespace(id=uuid.uuid4()), db=db_low)
    assert "<= resources.low_stock_threshold" in low_sqls[0]
    assert "> %(param_1)s" not in low_sqls[0]

    # Operational intelligence consumable_stock keeps depleted (avail=0) as is_low_stock=True
    depleted = SimpleNamespace(
        id=uuid.uuid4(),
        sku="EMPTY-1",
        name="Empty Spool",
        unit_of_measure="spool",
        on_hand_qty=Decimal("0.000"),
        reserved_qty=Decimal("0.000"),
        allocated_qty=Decimal("0.000"),
        unavailable_qty=Decimal("0.000"),
        low_stock_threshold=Decimal("5.000"),
    )
    intel_sqls: list[str] = []
    db_intel = MagicMock()

    def exec_intel(stmt):
        intel_sqls.append(_compile_pg(stmt))
        r = MagicMock()
        r.scalar_one.return_value = 1
        r.scalars.return_value.all.return_value = [depleted]
        return r

    db_intel.execute.side_effect = exec_intel
    res_intel = OperationalIntelligenceService.get_consumable_stock(
        db_intel, low_stock_only=True
    )
    assert "<= resources.low_stock_threshold" in intel_sqls[0]
    assert "> %(param_1)s" not in intel_sqls[0]
    assert res_intel.low_stock_total == 1
    assert res_intel.items[0].available_qty == Decimal("0.000")
    assert res_intel.items[0].is_low_stock is True


# --- W13: top-level AuditLog.reason + retained after_data["reason"] ---


@pytest.mark.parametrize("mv_type,delta", [("admin_correction", "-1"), ("loss_write_off", "-1")])
def test_w13_stock_adjustment_populates_audit_reason_and_after_data(
    mv_type: str, delta: str
) -> None:
    db = MagicMock()
    res_id, actor_id, mv_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    fake_res = SimpleNamespace(
        id=res_id, resource_type="consumable", is_active=False, inventory_revision=2
    )
    fake_mv = SimpleNamespace(
        id=mv_id,
        movement_type=mv_type,
        quantity=Decimal("1.000"),
        on_hand_before=Decimal("5.000"),
        on_hand_after=Decimal("4.000"),
        reserved_before=Decimal("0.000"),
        reserved_after=Decimal("0.000"),
        allocated_before=Decimal("0.000"),
        allocated_after=Decimal("0.000"),
        unavailable_before=Decimal("0.000"),
        unavailable_after=Decimal("0.000"),
    )
    with (
        patch.object(resources_mod, "require_active_user"),
        patch.object(resources_mod, "lock_resources", return_value={res_id: fake_res}),
        patch.object(resources_mod.InventoryService, "apply_movement", return_value=fake_mv),
        patch.object(resources_mod, "record_audit_log") as mock_audit,
    ):
        ResourceService.record_stock_adjustment(
            db,
            resource_id=res_id,
            actor_id=actor_id,
            movement_type=mv_type,
            quantity_delta=Decimal(delta),
            reason="  Inactive reconciliation  ",
        )
    mock_audit.assert_called_once()
    kwargs = mock_audit.call_args.kwargs
    assert kwargs["reason"] == "Inactive reconciliation"
    assert kwargs["after_data"]["reason"] == "Inactive reconciliation"


def test_w13_physical_count_zero_diff_and_adjusted_populate_audit_reason() -> None:
    res_id, actor_id, mv_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    # Zero-difference verification
    fake_res_zero = SimpleNamespace(
        id=res_id,
        resource_type="consumable",
        on_hand_qty=Decimal("5.000"),
        inventory_revision=1,
    )
    with (
        patch.object(resources_mod, "require_active_user"),
        patch.object(resources_mod, "lock_resources", return_value={res_id: fake_res_zero}),
        patch.object(resources_mod.InventoryService, "apply_movement") as mock_apply,
        patch.object(resources_mod, "record_audit_log") as mock_audit,
    ):
        res, mv, no_change = ResourceService.record_physical_count(
            MagicMock(),
            resource_id=res_id,
            actor_id=actor_id,
            counted_quantity=Decimal("5.000"),
            expected_revision=1,
            reason="  Count matches  ",
        )
    assert res is fake_res_zero
    assert mv is None
    assert no_change is True
    mock_apply.assert_not_called()
    assert mock_audit.call_args.kwargs["action"] == "inventory.physical_count_verified"
    assert mock_audit.call_args.kwargs["reason"] == "Count matches"
    assert mock_audit.call_args.kwargs["after_data"]["reason"] == "Count matches"

    # Adjusted count
    fake_res_adj = SimpleNamespace(
        id=res_id,
        resource_type="consumable",
        on_hand_qty=Decimal("5.000"),
        inventory_revision=2,
    )
    fake_mv = SimpleNamespace(
        id=mv_id,
        movement_type="consumable_adjustment",
        on_hand_before=Decimal("5.000"),
        on_hand_after=Decimal("4.000"),
    )
    with (
        patch.object(resources_mod, "require_active_user"),
        patch.object(resources_mod, "lock_resources", return_value={res_id: fake_res_adj}),
        patch.object(resources_mod.InventoryService, "apply_movement", return_value=fake_mv),
        patch.object(resources_mod, "record_audit_log") as mock_audit_adj,
    ):
        ResourceService.record_physical_count(
            MagicMock(),
            resource_id=res_id,
            actor_id=actor_id,
            counted_quantity=Decimal("4.000"),
            expected_revision=2,
            reason="  Short by one  ",
        )
    assert mock_audit_adj.call_args.kwargs["action"] == "inventory.physical_count_adjusted"
    assert mock_audit_adj.call_args.kwargs["reason"] == "Short by one"
    assert mock_audit_adj.call_args.kwargs["after_data"]["reason"] == "Short by one"


def test_w13_blank_reason_rejected_and_replay_skips_audit() -> None:
    res_id, actor_id = uuid.uuid4(), uuid.uuid4()
    with (
        patch.object(resources_mod, "require_active_user"),
        patch.object(resources_mod, "record_audit_log") as mock_audit,
        pytest.raises(ValidationError, match="non-empty"),
    ):
        ResourceService.record_stock_adjustment(
            MagicMock(),
            resource_id=res_id,
            actor_id=actor_id,
            movement_type="admin_correction",
            quantity_delta=Decimal(-1),
            reason="   ",
        )
    mock_audit.assert_not_called()

    # Exact replay returns stored 200 without invoking service or writing a second audit.
    now_iso = "2026-12-28T00:00:00Z"
    stored = {
        "resource": {
            "id": str(res_id),
            "category_id": str(uuid.uuid4()),
            "name": "PLA",
            "sku": "PLA-1",
            "resource_type": "consumable",
            "usage_mode": "take_away",
            "unit_of_measure": "kg",
            "on_hand_qty": "5.000",
            "reserved_qty": "0.000",
            "allocated_qty": "0.000",
            "unavailable_qty": "0.000",
            "available_qty": "5.000",
            "low_stock_threshold": "0.000",
            "inventory_revision": "1",
            "requires_approval": True,
            "is_active": False,
            "created_at": now_iso,
            "updated_at": now_iso,
        },
        "movement": None,
        "no_change": True,
        "replayed": False,
    }
    hit = IdempotencyRecord(
        actor_id=actor_id,
        operation="physical_count",
        target_type="resource",
        target_id=res_id,
        idempotency_key="pc-replay-1",
        request_hash="0" * 64,
        response_status=200,
        response_body=stored,
    )
    perms = {PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE}
    client = _make_mock_client(MagicMock())
    try:
        with (
            patch.object(
                AuthService,
                "get_user_roles_and_permissions",
                return_value=(["admin"], perms),
            ),
            patch("app.api.inventory.lookup_idempotency_record", return_value=hit),
            patch.object(ResourceService, "record_physical_count") as mock_pc,
            patch.object(resources_mod, "record_audit_log") as mock_audit_replay,
        ):
            resp = client.post(
                f"/api/v1/inventory/resources/{res_id}/physical-counts",
                json={
                    "counted_quantity": "5.000",
                    "expected_revision": "1",
                    "reason": "Count matches",
                },
                headers={"Idempotency-Key": "pc-replay-1"},
            )
        assert resp.status_code == 200
        assert resp.json()["replayed"] is True
        mock_pc.assert_not_called()
        mock_audit_replay.assert_not_called()
    finally:
        _clear_overrides()


# --- Student catalog projection preservation ---


def test_student_catalog_ten_field_allowlist_preserved() -> None:
    expected = {
        "id",
        "category_id",
        "name",
        "description",
        "resource_type",
        "usage_mode",
        "unit_of_measure",
        "requires_approval",
        "in_stock",
        "available_qty",
    }
    assert set(CatalogResourceResponse.model_fields) == expected
    forbidden = {
        "location",
        "sku",
        "low_stock_threshold",
        "on_hand_qty",
        "reserved_qty",
        "allocated_qty",
        "unavailable_qty",
        "notes",
        "inventory_revision",
        "created_at",
        "updated_at",
        "category_name",
        "request_eligible",
        "booking_eligible",
    }
    assert set(CatalogResourceResponse.model_fields).isdisjoint(forbidden)
