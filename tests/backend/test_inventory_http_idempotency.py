"""Inventory key validation and replay with no database access."""

from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from app.api import inventory
from app.api.deps import get_current_user, require_csrf
from app.core.database import get_db
from app.core.permissions import PERM_INVENTORY_MANAGE, PERM_INVENTORY_READ
from app.main import create_app
from fastapi import Response
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

MUTATIONS = {
    "resources/{resource_id}/receipts": {"quantity": "1"},
    "resources/{resource_id}/adjustments": {
        "movement_type": "admin_correction",
        "quantity_delta": "1",
    },
    "resources/{resource_id}/physical-counts": {
        "counted_quantity": "1",
        "expected_revision": 0,
    },
    "resources/{resource_id}/assets": {"asset_tag": "tool"},
    "assets/{asset_id}/retire": {},
}


@pytest.fixture(scope="module")
def client():
    app = create_app()
    user = SimpleNamespace(id=uuid4())
    app.dependency_overrides[get_db] = lambda: Mock()
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_csrf] = lambda: None
    with (
        patch(
            "app.api.deps.AuthService.get_user_roles_and_permissions",
            return_value=([], {PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE}),
        ),
        TestClient(app) as tc,
    ):
        yield tc


def test_openapi_inventory_key_scope(client):
    documented = {
        path: param
        for path, item in client.app.openapi()["paths"].items()
        for param in item.get("post", {}).get("parameters", [])
        if param["in"] == "header" and param["name"] == "Idempotency-Key"
    }
    assert set(documented) == {f"/api/v1/inventory/{path}" for path in MUTATIONS}
    for param in documented.values():
        assert not param["required"]
        assert "idempotency_key" in param["description"]
        assert "required" in param["description"]


@pytest.mark.parametrize("path", MUTATIONS)
def test_http_key_matrix(client, path):
    url = "/api/v1/inventory/" + path.format(resource_id=uuid4(), asset_id=uuid4())

    def submit(headers, body):
        payload = {**MUTATIONS[path], "reason": "Check key"}
        if body is not None:
            payload["idempotency_key"] = body
        return client.post(
            url, json=payload, headers=[("Idempotency-Key", h) for h in headers]
        )

    # Stop accepted requests at the lookup boundary, before any business service runs.
    with patch.object(
        inventory,
        "lookup_idempotency_record",
        side_effect=inventory.NotFoundError("boundary"),
    ) as lookup:
        for headers, body in [
            ([], None),
            (["Key"], "key"),
            ([""], "valid"),
            (["   "], None),
            ([], ""),
            (["valid"], "  "),
            (["x" * 129], None),
            ([], "x" * 129),
            (["a", "b"], None),
            (["a", "a"], "a"),
            (["a, b"], None),
            ([], "a,b"),
            (["valid"], "a,b"),
        ]:
            assert submit(headers, body).status_code == 422, (headers, body)
        lookup.assert_not_called()
        key = "K" * 128
        for headers, body in [([key], None), ([], key), ([key], key)]:
            assert submit(headers, body).status_code == 404
        assert lookup.call_count == 3
        assert lookup.call_args.kwargs["idempotency_key"] == key
        assert all(
            call.kwargs == lookup.call_args.kwargs for call in lookup.call_args_list
        )


@pytest.mark.parametrize("failure", ["movement", "conflict", "integrity"])
def test_header_retry_uses_winning_snapshot(failure):
    db = Mock()
    snapshot = {"replayed": False, "resource": {"inventory_revision": "1"}}
    winner = SimpleNamespace(response_body=snapshot)
    with (
        patch.object(
            inventory, "lookup_idempotency_record", side_effect=[None, winner]
        ) as lookup,
        patch.object(inventory, "reject_legacy_inventory_duplicate"),
        patch.object(inventory.ResourceService, "record_stock_receipt") as service,
        patch.object(inventory.StockOperationResponse, "model_validate") as validate,
    ):
        if failure == "movement":
            service.return_value = (Mock(), Mock(), True)
        elif failure == "conflict":
            service.side_effect = inventory.ConflictError("stale revision")
        else:
            service.side_effect = IntegrityError("duplicate", {}, Exception())
        response = Response(status_code=201)
        result = inventory.record_stock_receipt(
            resource_id=uuid4(),
            payload=inventory.StockReceiptPayload(quantity=1, reason="Retry"),
            response=response,
            key_headers=[" retry "],
            admin=SimpleNamespace(id=uuid4()),
            db=db,
        )
        assert response.status_code == 200
        assert result is validate.return_value
        validate.assert_called_once_with({**snapshot, "replayed": True})
        assert lookup.call_args_list[0] == lookup.call_args_list[1]
        assert lookup.call_args.kwargs["idempotency_key"] == "retry"
        db.rollback.assert_called_once()
        db.refresh.assert_not_called()
        db.add.assert_not_called()


@pytest.mark.parametrize("path", MUTATIONS)
def test_legacy_conflict_stops_mutation(client, path):
    url = "/api/v1/inventory/" + path.format(resource_id=uuid4(), asset_id=uuid4())
    with (
        patch.object(
            inventory, "lookup_idempotency_record", return_value=None
        ) as lookup,
        patch.object(
            inventory,
            "reject_legacy_inventory_duplicate",
            side_effect=inventory.ConflictError("Reconcile before retrying."),
        ) as legacy,
        patch.object(inventory, "store_idempotency_record") as store,
    ):
        result = client.post(
            url,
            json={**MUTATIONS[path], "reason": "Retry legacy"},
            headers={"Idempotency-Key": "legacy"},
        )
    assert result.status_code == 409
    assert result.json() == {"detail": "Reconcile before retrying."}
    assert lookup.call_count == 2  # Recheck for a racing durable winner.
    assert legacy.call_args.kwargs["idempotency_key"] == "legacy"
    store.assert_not_called()
