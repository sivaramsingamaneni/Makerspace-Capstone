"""Historical non-consumable recovery through real Inventory handlers with a DB double."""

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from app.api import inventory
from app.api.deps import get_current_session, get_current_user
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import hash_token
from app.models.catalog import Resource
from app.models.inventory import IdempotencyRecord
from app.services import resources
from app.services.idempotency import compute_request_hash
from fastapi.testclient import TestClient

NOW = datetime(2026, 1, 1, tzinfo=UTC)
HEADERS = {"Idempotency-Key": "historical-key", "X-CSRF-Token": "test-csrf"}
CASES = (
    ("receipts", "stock_receipt", "quantity", "1.000", "stock_receipt", 201),
    (
        "adjustments",
        "stock_adjustment",
        "quantity_delta",
        "-1.000",
        "admin_correction",
        201,
    ),
    (
        "physical-counts",
        "physical_count",
        "counted_quantity",
        "6.000",
        "admin_correction",
        201,
    ),
    ("physical-counts", "physical_count", "counted_quantity", "5.000", None, 200),
)


@pytest.fixture(
    params=CASES, ids=("receipt", "adjustment", "adjusted-count", "zero-count")
)
def historical(request, monkeypatch):
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    from app.main import create_app

    route, operation, field, amount, movement_type, status = request.param
    target, actor = uuid4(), uuid4()
    path = f"/api/v1/inventory/resources/{target}/{route}"
    lookup = f"/api/v1/inventory/operations/{operation}/outcome"
    body = {
        field: amount,
        "expected_revision": " ٠４ ",
        "reason": "  Historical movement  ",
    }
    canonical = {
        field: amount,
        "expected_revision": "4",
        "reason": "Historical movement",
    }
    if operation == "stock_adjustment":
        body["movement_type"] = canonical["movement_type"] = movement_type
    if operation != "physical_count":
        canonical.update(reference_type=None, reference_id=None)
    prior_on_hand = 5
    on_hand = {"stock_receipt": 6, "stock_adjustment": 4}.get(
        operation, int(Decimal(amount))
    )
    resource = inventory.InventoryResourceResponse(
        id=target,
        category_id=uuid4(),
        sku="HISTORICAL",
        name="Historical tool",
        resource_type="reusable_tool",
        usage_mode="take_away",
        unit_of_measure="unit",
        on_hand_qty=on_hand,
        available_qty=on_hand,
        reserved_qty=0,
        allocated_qty=0,
        unavailable_qty=0,
        low_stock_threshold=0,
        inventory_revision="5" if movement_type else "4",
        is_active=True,
        created_at=NOW,
        updated_at=NOW,
    )
    movement = None
    if movement_type is not None:
        balances = {
            f"{counter}_{moment}": 0
            for counter in ("reserved", "allocated", "unavailable")
            for moment in ("before", "after")
        }
        movement = inventory.InventoryMovementResponse(
            id=uuid4(),
            resource_id=target,
            resource_type="reusable_tool",
            movement_type=movement_type,
            quantity=1,
            on_hand_before=prior_on_hand,
            on_hand_after=on_hand,
            actor_id=actor,
            reason="Historical movement",
            created_at=NOW,
            **balances,
        )
    if operation == "physical_count":
        response = inventory.PhysicalCountResponse(
            resource=resource,
            movement=movement,
            no_change=movement is None,
        )
    else:
        response = inventory.StockOperationResponse(
            resource=resource, movement=movement
        )
    record = IdempotencyRecord(
        actor_id=actor,
        operation=operation,
        idempotency_key=HEADERS["Idempotency-Key"],
        target_type="resource",
        target_id=target,
        request_hash=compute_request_hash({"resource_id": str(target), **canonical}),
        response_status=status,
        response_body=response.model_dump(mode="json"),
    )
    db = Mock()
    permissions = {"inventory.read", "inventory.manage"}
    settings = Settings(_env_file=None, environment="development")
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=actor)
    app.dependency_overrides[get_current_session] = lambda: SimpleNamespace(
        csrf_token_hash=hash_token(HEADERS["X-CSRF-Token"]),
    )
    monkeypatch.setattr(
        "app.api.deps.AuthService.get_user_roles_and_permissions",
        lambda *_args, **_kwargs: ([], permissions),
    )
    guard = Mock(wraps=resources._require_aggregate_consumable)
    monkeypatch.setattr(resources, "_require_aggregate_consumable", guard)
    store = Mock()
    monkeypatch.setattr(inventory, "store_idempotency_record", store)
    db.execute.return_value.scalar_one_or_none.return_value = record
    db.execute.return_value.scalars.return_value.all.return_value = []
    with TestClient(app) as client:
        yield SimpleNamespace(
            db=db,
            client=client,
            permissions=permissions,
            path=path,
            lookup=lookup,
            target=target,
            record=record,
            body=body,
            guard=guard,
            store=store,
        )
    store.assert_not_called()
    db.add.assert_not_called()


def test_nonconsumable_historical_exact_replay_and_w11(historical):
    case = historical
    response = case.client.post(case.path, json=case.body, headers=HEADERS)
    assert response.status_code == 200, response.text
    assert response.json() == {**case.record.response_body, "replayed": True}
    assert case.record.response_body["replayed"] is False
    outcome = case.client.get(
        case.lookup, params={"target_id": case.target}, headers=HEADERS
    )
    assert outcome.status_code == 200
    assert outcome.headers["Cache-Control"] == "no-store"
    assert outcome.json()["original_status"] == case.record.response_status
    assert outcome.json()["original_response"] == case.record.response_body
    assert outcome.json()["outcome"] == "committed"
    case.guard.assert_not_called()


def test_historical_mismatch_legacy_and_revoked_permissions_precede_guard(historical):
    case = historical
    for path, body in (
        (case.path, {**case.body, "reason": "changed"}),
        (case.path.replace(str(case.target), str(uuid4())), case.body),
    ):
        response = case.client.post(path, json=body, headers=HEADERS)
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "IDEMPOTENCY_KEY_REUSED"

    response = case.client.get(
        case.lookup, params={"target_id": uuid4()}, headers=HEADERS
    )
    assert response.status_code == 409
    assert response.json()["code"] == "IDEMPOTENCY_KEY_REUSED"

    case.permissions.remove("inventory.manage")
    case.db.execute.reset_mock()
    assert (
        case.client.post(case.path, json=case.body, headers=HEADERS).status_code == 403
    )
    assert (
        case.client.get(
            case.lookup, params={"target_id": case.target}, headers=HEADERS
        ).status_code
        == 403
    )
    case.db.execute.assert_not_called()
    case.permissions.add("inventory.manage")

    case.db.execute.return_value.scalar_one_or_none.return_value = None
    case.db.execute.return_value.scalars.return_value.all.return_value = [case.target]
    response = case.client.post(case.path, json=case.body, headers=HEADERS)
    assert response.status_code == 409
    assert response.json()["code"] == "LEGACY_RECONCILIATION_REQUIRED"
    outcome = case.client.get(
        case.lookup, params={"target_id": case.target}, headers=HEADERS
    )
    assert outcome.json()["outcome"] == "legacy_reconciliation_required"
    case.guard.assert_not_called()


def test_fresh_nonconsumable_submission_rejects_without_durable_result(
    historical, monkeypatch
):
    case = historical
    resource = Resource(
        id=case.target,
        resource_type="reusable_tool",
        usage_mode="take_away",
        is_active=True,
        inventory_revision=4,
        on_hand_qty=Decimal(5),
        reserved_qty=Decimal(0),
        allocated_qty=Decimal(0),
        unavailable_qty=Decimal(0),
    )
    audit = Mock()
    monkeypatch.setattr(resources, "require_active_user", Mock())
    monkeypatch.setattr(
        resources, "lock_resources", Mock(return_value={case.target: resource})
    )
    monkeypatch.setattr(resources, "record_audit_log", audit)
    case.db.execute.return_value.scalar_one_or_none.return_value = None
    response = case.client.post(case.path, json=case.body, headers=HEADERS)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "VALIDATION_ERROR"
    case.guard.assert_called_once_with(resource)
    assert (resource.inventory_revision, resource.on_hand_qty) == (4, 5)
    case.db.flush.assert_not_called()
    case.db.commit.assert_not_called()
    audit.assert_not_called()
