"""Focused W18 numeric storage, fingerprint and replay regressions."""

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID

import pytest
from app.api import inventory
from app.api.deps import get_current_user, require_csrf
from app.core.config import Settings
from app.core.database import get_db
from app.services.errors import InsufficientStockError, ValidationError
from app.services.idempotency import compute_request_hash, format_decimal_3
from app.services.inventory import InventoryService
from app.services.inventory_numbers import (
    MAX_INVENTORY_QUANTITY,
    normalize_inventory_quantity,
)
from app.services.resources import _validate_threshold
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient

D = Decimal
TARGET, ACTOR = UUID(int=1), UUID(int=2)
MAX = MAX_INVENTORY_QUANTITY


@pytest.mark.parametrize(
    "value, expected",
    [
        ("1.234", "1.234"),
        ("1.2340", "1.234"),
        ("105E-1", "10.500"),
        ("99999999999.999", "99999999999.999"),
        ("-99999999999.999", "-99999999999.999"),
        ("-0E-1000030", "-0.000"),
    ],
)
def test_exact_quantity(value, expected):
    assert normalize_inventory_quantity(D(value)).as_tuple() == D(expected).as_tuple()


@pytest.mark.parametrize(
    "value",
    [
        "NaN",
        "sNaN",
        "Infinity",
        "-Infinity",
        "100000000000.000",
        "-100000000000.000",
        "1E+1000000",
        "1E-1000030",
        "0.0001",
        "1.2340000000000000000000000000001",
    ],
)
def test_invalid_quantity(value):
    with pytest.raises(ValidationError):
        normalize_inventory_quantity(D(value))


@pytest.mark.parametrize("value", ["1.2345", "NaN", "100000000000", "-0.001"])
def test_invalid_threshold(value):
    with pytest.raises(ValidationError):
        _validate_threshold("consumable", D(value))


def test_threshold_zero_max_and_existing_integrality():
    assert _validate_threshold("consumable", MAX) == MAX
    assert _validate_threshold("asset", D(0)) == D(0)
    with pytest.raises(ValidationError, match="integer"):
        _validate_threshold("asset", D("1.001"))


def _resource(qty, *, kind="consumable"):
    return SimpleNamespace(
        id=TARGET,
        resource_type=kind,
        on_hand_qty=D(qty),
        reserved_qty=D(0),
        allocated_qty=D(0),
        unavailable_qty=D(0),
        inventory_revision=9,
        is_active=True,
    )


@pytest.mark.parametrize("field", ["on_hand", "reserved", "allocated", "unavailable"])
def test_counter_overflow_before_mutation(field):
    res = _resource(MAX)
    setattr(res, f"{field}_qty", MAX)
    db = Mock()
    with pytest.raises(ValidationError, match=f"Resulting {field}_qty"):
        InventoryService.apply_movement(
            db,
            resource_id=TARGET,
            movement_type="admin_correction",
            reason="Boundary",
            actor_id=ACTOR,
            quantity=D("0.001"),
            locked_resource=res,
            **{f"{field}_delta": D("0.001")},
        )
    assert res.inventory_revision == 9
    assert getattr(res, f"{field}_qty") == MAX
    db.add.assert_not_called()
    db.flush.assert_not_called()


def test_balance_exact_boundary_sufficiency_and_revision():
    res = _resource("99999999999.998")
    db = Mock()
    kwargs = {
        "resource_id": TARGET,
        "movement_type": "admin_correction",
        "actor_id": ACTOR,
        "reason": "Boundary",
        "locked_resource": res,
    }
    movement = InventoryService.apply_movement(
        db, **kwargs, quantity=D("0.001"), on_hand_delta=D("0.001")
    )
    assert movement.on_hand_after == res.on_hand_qty == MAX
    assert res.inventory_revision == 10
    InventoryService.apply_movement(db, **kwargs, quantity=MAX, on_hand_delta=-MAX)
    with pytest.raises(InsufficientStockError):
        InventoryService.apply_movement(
            db, **kwargs, quantity=D("0.001"), on_hand_delta=D("-0.001")
        )
    assert res.on_hand_qty == D(0)
    assert res.inventory_revision == 11
    db.commit.assert_not_called()


@pytest.mark.parametrize(
    "fn,payload,target_arg,digest",
    [
        (
            inventory.record_stock_receipt,
            inventory.StockReceiptPayload(quantity="10.5", reason=" W18 "),
            "resource_id",
            "8823ecff53d29ca4c6832d8d3807cbd9c46b3fdfe381f8cdc3d5b4dffc95ce22",
        ),
        (
            inventory.record_stock_receipt,
            inventory.StockReceiptPayload(quantity="10.5000", reason=" W18 "),
            "resource_id",
            "8823ecff53d29ca4c6832d8d3807cbd9c46b3fdfe381f8cdc3d5b4dffc95ce22",
        ),
        (
            inventory.record_stock_adjustment,
            inventory.StockAdjustmentPayload(
                quantity_delta="-1.2340",
                movement_type="admin_correction",
                reason=" W18 ",
            ),
            "resource_id",
            "b4cd5638fc714c965bff02777d73dca31cc8a9c23b79d14896cf08812f454bba",
        ),
        (
            inventory.record_physical_count,
            inventory.PhysicalCountPayload(
                counted_quantity="-0.0000", expected_revision="0", reason=" W18 "
            ),
            "resource_id",
            "87b30b51a9afeaf1c2f74a1846f034f78617d463a0bbaa9f6aacf5e04012fed5",
        ),
        (
            inventory.register_resource_asset,
            inventory.CreateAssetPayload(asset_tag=" A1 ", reason=" W18 "),
            "resource_id",
            "a70de83e62411a7b219b31aa9cf1231579fc183d4583444a68b8d6e82664ceb8",
        ),
        (
            inventory.retire_asset,
            inventory.RetireAssetPayload(reason=" W18 "),
            "asset_id",
            "97d907da7e6786ddfa784c54093d7a07226dbed18bb8c7b16266536aeb169d3d",
        ),
    ],
)
def test_pre_w18_handler_fingerprints(fn, payload, target_arg, digest):
    with (
        patch.object(
            inventory,
            "lookup_idempotency_record",
            side_effect=inventory.NotFoundError("lookup boundary"),
        ) as lookup,
        pytest.raises(HTTPException) as err,
    ):
        fn(
            **{target_arg: TARGET},
            payload=payload,
            response=Response(),
            key_headers=["test"],
            admin=Mock(id=ACTOR),
            db=Mock(),
        )
    assert err.value.status_code == 404
    if fn is inventory.record_physical_count:
        assert lookup.call_args.kwargs["legacy_zero_request_hash"] == digest
        assert lookup.call_args.kwargs["request_hash"] == compute_request_hash(
            {
                "resource_id": str(TARGET),
                "counted_quantity": "0.000",
                "expected_revision": "0",
                "reason": "W18",
            }
        )
    else:
        assert lookup.call_args.kwargs["request_hash"] == digest


def test_historical_count_replays_before_strict_storage_validation():
    raw = D("1E-1000030")
    assert format_decimal_3(raw) == "0.000"
    with pytest.raises(ValidationError):
        normalize_inventory_quantity(raw)
    db = Mock()
    response = Response(status_code=201)
    timestamp = datetime(2026, 1, 1, tzinfo=UTC)
    resource = inventory.InventoryResourceResponse(
        id=TARGET,
        category_id=TARGET,
        name="Stock",
        sku="W18",
        resource_type="consumable",
        usage_mode="take_away",
        unit_of_measure="unit",
        on_hand_qty=0,
        reserved_qty=0,
        allocated_qty=0,
        unavailable_qty=0,
        available_qty=0,
        low_stock_threshold=0,
        inventory_revision="9",
        is_active=True,
        created_at=timestamp,
        updated_at=timestamp,
    )
    snapshot = inventory.PhysicalCountResponse(resource=resource, no_change=True)
    with (
        patch.object(
            inventory,
            "lookup_idempotency_record",
            return_value=SimpleNamespace(
                response_body=snapshot.model_dump(mode="json")
            ),
        ),
        patch.object(inventory.ResourceService, "record_physical_count") as mutate,
        patch.object(inventory, "store_idempotency_record") as store,
    ):
        replay = inventory.record_physical_count(
            TARGET,
            inventory.PhysicalCountPayload(
                counted_quantity=raw, expected_revision=9, reason="Count"
            ),
            response,
            key_headers=["historic"],
            admin=Mock(id=ACTOR),
            db=db,
        )
    assert response.status_code == 200
    assert replay == snapshot.model_copy(update={"replayed": True})
    mutate.assert_not_called()
    store.assert_not_called()
    db.add.assert_not_called()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    from app.main import create_app

    app = create_app()
    db = Mock()
    db.execute.return_value.scalar_one_or_none.return_value = None
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=ACTOR)
    app.dependency_overrides[require_csrf] = lambda: None
    monkeypatch.setattr(
        "app.api.deps.AuthService.get_user_roles_and_permissions",
        lambda *a, **k: ([], {"inventory.read", "inventory.manage"}),
    )
    monkeypatch.setattr("app.services.resources.require_active_user", lambda *a: None)
    monkeypatch.setattr(inventory, "lookup_idempotency_record", lambda *a, **k: None)
    monkeypatch.setattr(
        inventory, "reject_legacy_inventory_duplicate", lambda *a, **k: None
    )
    with TestClient(app) as tc:
        yield tc, db


@pytest.mark.parametrize(
    "value", ["100000000000", "1E+1000000", "NaN", "1.2340000000000000000000000000001"]
)
def test_receipt_invalid_storage_quantity_http(client, value):
    tc, db = client
    result = tc.post(
        f"/api/v1/inventory/resources/{TARGET}/receipts",
        json={"quantity": value, "reason": "W18"},
        headers={"Idempotency-Key": "w18"},
    )
    assert result.status_code == 422
    assert result.json()["code"] == "VALIDATION_ERROR"
    db.add.assert_not_called()


def test_receipt_overflow_http_rolls_back(client, monkeypatch):
    tc, db = client
    resource = _resource("99999999999.000")
    monkeypatch.setattr(
        "app.services.resources.lock_resources", lambda *a, **k: {TARGET: resource}
    )
    response = tc.post(
        f"/api/v1/inventory/resources/{TARGET}/receipts",
        json={"quantity": "1", "reason": "W18"},
        headers={"Idempotency-Key": "w18"},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert (
        resource.on_hand_qty == D("99999999999.000")
        and resource.inventory_revision == 9
    )
    db.add.assert_not_called()
    db.rollback.assert_called_once()


@pytest.mark.parametrize(
    "endpoint,fields",
    [
        ("receipts", {"quantity": str(MAX)}),
        (
            "adjustments",
            {"movement_type": "admin_correction", "quantity_delta": str(MAX)},
        ),
    ],
)
def test_long_key_winner_replays_after_prospective_overflow(
    client, monkeypatch, endpoint, fields
):
    _, db = client
    locked = _resource(MAX)
    locked.inventory_revision = 1
    winner = SimpleNamespace(
        response_body={"resource": {"inventory_revision": "1"}, "replayed": False}
    )
    lookup = Mock(side_effect=[None, winner])
    monkeypatch.setattr(inventory, "lookup_idempotency_record", lookup)
    monkeypatch.setattr(
        "app.services.resources.lock_resources", lambda *a, **k: {TARGET: locked}
    )
    with patch.object(inventory.StockOperationResponse, "model_validate") as replay:
        route, schema = {
            "receipts": (inventory.record_stock_receipt, inventory.StockReceiptPayload),
            "adjustments": (
                inventory.record_stock_adjustment,
                inventory.StockAdjustmentPayload,
            ),
        }[endpoint]
        response = Response(status_code=201)
        result = route(
            TARGET,
            schema(reason="Bounded race", **fields),
            response,
            key_headers=["K" * 128],
            admin=SimpleNamespace(id=ACTOR),
            db=db,
        )
        assert result is replay.return_value
    assert response.status_code == 200
    replay.assert_called_once_with({**winner.response_body, "replayed": True})
    assert lookup.call_count == 2
    assert lookup.call_args_list[0] == lookup.call_args_list[1]
    assert locked.on_hand_qty == MAX and locked.inventory_revision == 1
    db.add.assert_not_called()
    db.flush.assert_not_called()
    db.rollback.assert_called_once()


@pytest.mark.parametrize("stored_zero", ["0.000", "-0.000"])
@pytest.mark.parametrize("submitted_zero", ["0", "0.000", "-0", "-0.0", "-0.000"])
def test_physical_count_replays_both_historical_zero_hashes(
    stored_zero, submitted_zero
):
    db = Mock()
    snapshot = {"replayed": False, "no_change": True, "movement": None}
    db.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace(
        target_type="resource",
        target_id=TARGET,
        request_hash=compute_request_hash(
            {
                "resource_id": str(TARGET),
                "counted_quantity": stored_zero,
                "expected_revision": "9",
                "reason": "Count",
            }
        ),
        response_body=snapshot,
    )
    response = Response(status_code=201)
    with (
        patch.object(inventory.PhysicalCountResponse, "model_validate") as replay,
        patch.object(inventory.ResourceService, "record_physical_count") as mutate,
        patch.object(inventory, "store_idempotency_record") as store,
    ):
        result = inventory.record_physical_count(
            TARGET,
            inventory.PhysicalCountPayload(
                counted_quantity=submitted_zero, expected_revision="9", reason="Count"
            ),
            response,
            key_headers=["zero"],
            admin=SimpleNamespace(id=ACTOR),
            db=db,
        )
        assert result is replay.return_value
    assert response.status_code == 200
    replay.assert_called_once_with({**snapshot, "replayed": True})
    mutate.assert_not_called()
    store.assert_not_called()


@pytest.mark.parametrize("endpoint", ["register", "patch"])
@pytest.mark.parametrize(
    "fields, accepted",
    [
        ({"is_bookable": True, "max_booking_duration_minutes": 2147483647}, True),
        ({"is_bookable": True, "max_booking_duration_minutes": 2147483648}, False),
        ({"is_bookable": True, "max_booking_duration_minutes": 0}, False),
        ({"is_bookable": True, "max_booking_duration_minutes": -1}, False),
        ({"is_bookable": True, "max_booking_duration_minutes": None}, True),
        ({"is_bookable": True}, True),
        ({"is_bookable": False, "max_booking_duration_minutes": None}, True),
        ({"is_bookable": False}, True),
    ],
)
def test_asset_duration_request_validation(client, endpoint, fields, accepted):
    tc, db = client
    with (
        patch.object(
            inventory.AssetService,
            "register_asset",
            side_effect=inventory.NotFoundError("boundary"),
        ) as register,
        patch.object(
            inventory.AssetService,
            "update_asset_metadata",
            side_effect=inventory.NotFoundError("boundary"),
        ) as edit,
    ):
        if endpoint == "register":
            result = tc.post(
                f"/api/v1/inventory/resources/{TARGET}/assets",
                json={**fields, "asset_tag": "BOUND", "reason": "Duration"},
                headers={"Idempotency-Key": "asset-duration"},
            )
        else:
            result = tc.patch(f"/api/v1/inventory/assets/{TARGET}", json=fields)
        if accepted:
            assert result.status_code == 404
            service = register if endpoint == "register" else edit
            received = service.call_args.kwargs["max_booking_duration_minutes"]
            if endpoint == "patch" and "max_booking_duration_minutes" not in fields:
                assert received is inventory._ASSET_UNSET
            else:
                assert received == fields.get("max_booking_duration_minutes")
        else:
            assert result.status_code == 422
            assert result.json()["code"] == "VALIDATION_ERROR"
            assert result.json()["detail"][0]["loc"] == [
                "body",
                "max_booking_duration_minutes",
            ]
            register.assert_not_called()
            edit.assert_not_called()
    db.add.assert_not_called()


@pytest.mark.parametrize(
    "bookable,value,detail",
    [
        (True, 2147483647, None),
        (True, 2147483648, "cannot exceed"),
        (True, 0, "greater than zero"),
        (True, -1, "greater than zero"),
        (True, None, None),
        (False, None, None),
        (False, 2147483647, "must be null"),
    ],
)
def test_shared_domain_bookability_duration_limit(bookable, value, detail):
    from app.services.assets import _validate_bookability

    kwargs = {
        "usage_mode": "both",
        "is_bookable": bookable,
        "max_booking_duration_minutes": value,
    }
    if detail is None:
        _validate_bookability(**kwargs)
    else:
        with pytest.raises(ValidationError, match=detail):
            _validate_bookability(**kwargs)


@pytest.mark.parametrize("operation", ["register", "edit"])
def test_direct_asset_service_rejects_duration_before_writes(monkeypatch, operation):
    from app.services import assets

    db = Mock()
    resource = _resource("0", kind="asset")
    resource.usage_mode = "both"
    asset = SimpleNamespace(
        id=TARGET,
        status="available",
        condition="good",
        usage_mode="both",
        is_bookable=True,
        max_booking_duration_minutes=120,
    )
    monkeypatch.setattr(assets, "require_active_user", Mock())
    monkeypatch.setattr(assets, "lock_resources", lambda *a, **k: {TARGET: resource})
    monkeypatch.setattr(assets, "lock_assets", lambda *a, **k: {TARGET: asset})
    audit = Mock()
    monkeypatch.setattr(assets, "record_audit_log", audit)
    before = (vars(resource).copy(), vars(asset).copy())
    fields = {"is_bookable": True, "max_booking_duration_minutes": 2147483648}
    with pytest.raises(ValidationError, match="cannot exceed 2147483647"):
        if operation == "register":
            assets.AssetService.register_asset(
                db, resource_id=TARGET, actor_id=ACTOR, asset_tag="N1A", **fields
            )
        else:
            assets.AssetService.update_asset_metadata(
                db, asset_id=TARGET, actor_id=ACTOR, **fields
            )
    assert (vars(resource), vars(asset)) == before
    db.add.assert_not_called()
    db.flush.assert_not_called()
    audit.assert_not_called()


@pytest.mark.parametrize("value", [None, "0.0001", "100000000000"])
def test_threshold_validation_http(client, value):
    tc, db = client
    response = tc.post(
        "/api/v1/inventory/resources",
        json={
            "category_id": str(TARGET),
            "sku": "W18",
            "name": "Stock",
            "resource_type": "consumable",
            "low_stock_threshold": value,
        },
    )
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"
    db.add.assert_not_called()
