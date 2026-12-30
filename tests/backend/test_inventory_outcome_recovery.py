"""Focused DB-independent unit tests for W11 Option A operation outcome recovery.

Uses mocked database sessions and dependency overrides (no PostgreSQL connection).
"""

import uuid
from unittest.mock import Mock, patch

import pytest
from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.permissions import PERM_INVENTORY_MANAGE, PERM_INVENTORY_READ
from app.main import create_app
from app.models.identity import User
from app.models.inventory import IdempotencyRecord
from app.services.errors import ConflictError, ValidationError
from app.services.idempotency import (
    INVENTORY_OPERATION_TARGET_TYPES,
    get_operation_outcome,
)
from fastapi.testclient import TestClient

ALL_OPERATIONS = tuple(INVENTORY_OPERATION_TARGET_TYPES.items())


def _make_user(permissions: set[str], user_id: uuid.UUID | None = None) -> User:
    user = Mock(spec=User)
    user.id = user_id or uuid.uuid4()
    user.is_active = True
    user.permission_codes = permissions
    return user


def _make_client(
    *,
    user: User | None,
    permissions: set[str] | None = None,
    db: Mock | None = None,
) -> tuple[TestClient, Mock]:
    app = create_app()
    mock_db = db or Mock()
    dev_settings = Settings(_env_file=None, environment="development")

    def _override_db():
        yield mock_db

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: dev_settings
    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user
        perms = permissions if permissions is not None else set()
        # Override permission lookup helper via patching in caller where needed.
        user._test_perms = perms  # type: ignore[attr-defined]
    return TestClient(app), mock_db


def _permission_patch(perms: set[str]):
    def _has_perms(_db, *, user_id):
        return ([], perms)

    return patch(
        "app.api.deps.AuthService.get_user_roles_and_permissions",
        side_effect=_has_perms,
    )


@pytest.mark.parametrize(("operation", "target_type"), ALL_OPERATIONS)
def test_committed_outcome_returns_exact_snapshot_and_no_internal_metadata(
    operation: str, target_type: str
) -> None:
    actor = _make_user({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE})
    target_id = uuid.uuid4()
    stored_body = {"resource": {"id": str(target_id), "inventory_revision": "3"}, "replayed": False}
    record = IdempotencyRecord(
        id=uuid.uuid4(),
        actor_id=actor.id,
        operation=operation,
        target_type=target_type,
        target_id=target_id,
        idempotency_key="OpKey-1",
        request_hash="a" * 64,
        response_status=201 if operation != "asset_retire" else 200,
        response_body=stored_body,
    )
    mock_db = Mock()
    mock_db.execute.return_value.scalar_one_or_none.return_value = record
    client, _ = _make_client(user=actor, db=mock_db)

    with _permission_patch({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE}):
        resp = client.get(
            f"/api/v1/inventory/operations/{operation}/outcome",
            params={"target_id": str(target_id)},
            headers={"Idempotency-Key": "  OpKey-1  "},
        )

    assert resp.status_code == 200, resp.text
    assert resp.headers.get("cache-control") == "no-store"
    data = resp.json()
    assert data == {
        "operation": operation,
        "outcome": "committed",
        "target_type": target_type,
        "target_id": str(target_id),
        "original_status": record.response_status,
        "original_response": stored_body,
    }
    for forbidden in ("request_hash", "actor_id", "id", "replayed", "created_at", "recorded_at"):
        assert forbidden not in data
    mock_db.add.assert_not_called()
    mock_db.commit.assert_not_called()


def test_unknown_outcome_when_no_durable_or_legacy_evidence() -> None:
    actor = _make_user({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE})
    target_id = uuid.uuid4()
    mock_db = Mock()
    mock_db.execute.return_value.scalar_one_or_none.return_value = None
    mock_db.execute.return_value.scalars.return_value.all.return_value = []
    client, _ = _make_client(user=actor, db=mock_db)

    with _permission_patch({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE}):
        resp = client.get(
            "/api/v1/inventory/operations/stock_receipt/outcome",
            params={"target_id": str(target_id)},
            headers={"Idempotency-Key": "missing-key"},
        )

    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-store"
    assert resp.json() == {
        "operation": "stock_receipt",
        "outcome": "unknown",
        "target_type": None,
        "target_id": None,
        "original_status": None,
        "original_response": None,
    }
    mock_db.add.assert_not_called()
    mock_db.commit.assert_not_called()


def test_legacy_evidence_returns_reconciliation_required_without_body() -> None:
    actor = _make_user({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE})
    target_id = uuid.uuid4()
    mock_db = Mock()
    mock_db.execute.return_value.scalar_one_or_none.return_value = None
    mock_db.execute.return_value.scalars.return_value.all.return_value = [target_id]
    client, _ = _make_client(user=actor, db=mock_db)

    with _permission_patch({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE}):
        resp = client.get(
            "/api/v1/inventory/operations/stock_receipt/outcome",
            params={"target_id": str(target_id)},
            headers={"Idempotency-Key": "legacy-key"},
        )

    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-store"
    assert resp.json() == {
        "operation": "stock_receipt",
        "outcome": "legacy_reconciliation_required",
        "target_type": None,
        "target_id": None,
        "original_status": None,
        "original_response": None,
    }


def test_cross_target_mismatch_returns_409_without_disclosure() -> None:
    actor = _make_user({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE})
    real_target = uuid.uuid4()
    wrong_target = uuid.uuid4()
    record = IdempotencyRecord(
        id=uuid.uuid4(),
        actor_id=actor.id,
        operation="asset_retire",
        target_type="resource_asset",
        target_id=real_target,
        idempotency_key="ret-1",
        request_hash="b" * 64,
        response_status=200,
        response_body={"secret_payload_marker": "do-not-leak"},
    )
    mock_db = Mock()
    mock_db.execute.return_value.scalar_one_or_none.return_value = record
    client, _ = _make_client(user=actor, db=mock_db)

    with _permission_patch({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE}):
        resp = client.get(
            "/api/v1/inventory/operations/asset_retire/outcome",
            params={"target_id": str(wrong_target)},
            headers={"Idempotency-Key": "ret-1"},
        )

    assert resp.status_code == 409
    assert resp.headers.get("cache-control") == "no-store"
    assert str(real_target) not in resp.text
    assert "do-not-leak" not in resp.text


@pytest.mark.parametrize(
    "perms",
    [set(), {PERM_INVENTORY_READ}, {PERM_INVENTORY_MANAGE}],
)
def test_requires_both_read_and_manage_before_lookup(perms: set[str]) -> None:
    actor = _make_user(perms)
    mock_db = Mock()
    client, _ = _make_client(user=actor, db=mock_db)

    with (
        _permission_patch(perms),
        patch("app.api.inventory.get_operation_outcome") as lookup_spy,
    ):
        resp = client.get(
            "/api/v1/inventory/operations/stock_receipt/outcome",
            params={"target_id": str(uuid.uuid4())},
            headers={"Idempotency-Key": "k"},
        )

    assert resp.status_code == 403
    assert resp.headers.get("cache-control") == "no-store"
    lookup_spy.assert_not_called()


def test_unauthenticated_returns_401_with_no_store() -> None:
    client, mock_db = _make_client(user=None)
    with patch("app.api.inventory.get_operation_outcome") as lookup_spy:
        resp = client.get(
            "/api/v1/inventory/operations/stock_receipt/outcome",
            params={"target_id": str(uuid.uuid4())},
            headers={"Idempotency-Key": "k"},
        )
    assert resp.status_code == 401
    assert resp.headers.get("cache-control") == "no-store"
    lookup_spy.assert_not_called()
    mock_db.execute.assert_not_called()


@pytest.mark.parametrize(
    ("operation", "headers", "params"),
    [
        ("bad_op", {"Idempotency-Key": "k"}, {"target_id": str(uuid.uuid4())}),
        ("stock_receipt", {}, {"target_id": str(uuid.uuid4())}),
        ("stock_receipt", {"Idempotency-Key": "   "}, {"target_id": str(uuid.uuid4())}),
        ("stock_receipt", {"Idempotency-Key": "x" * 129}, {"target_id": str(uuid.uuid4())}),
        ("stock_receipt", {"Idempotency-Key": "a,b"}, {"target_id": str(uuid.uuid4())}),
        ("stock_receipt", {"Idempotency-Key": "k"}, {}),
        ("stock_receipt", {"Idempotency-Key": "k"}, {"target_id": "not-a-uuid"}),
    ],
)
def test_validation_errors_return_422_with_no_store(operation, headers, params) -> None:
    actor = _make_user({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE})
    client, _ = _make_client(user=actor)
    with _permission_patch({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE}):
        resp = client.get(
            f"/api/v1/inventory/operations/{operation}/outcome",
            params=params,
            headers=headers,
        )
    assert resp.status_code == 422
    assert resp.headers.get("cache-control") == "no-store"


def test_repeated_idempotency_key_header_rejected() -> None:
    actor = _make_user({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE})
    client, _ = _make_client(user=actor)
    with _permission_patch({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE}):
        resp = client.get(
            "/api/v1/inventory/operations/stock_receipt/outcome",
            params={"target_id": str(uuid.uuid4())},
            headers=[("Idempotency-Key", "k1"), ("Idempotency-Key", "k2")],
        )
    assert resp.status_code == 422
    assert resp.headers.get("cache-control") == "no-store"


def test_durable_record_takes_precedence_over_legacy_lookup() -> None:
    actor_id = uuid.uuid4()
    target_id = uuid.uuid4()
    record = IdempotencyRecord(
        id=uuid.uuid4(),
        actor_id=actor_id,
        operation="stock_receipt",
        target_type="resource",
        target_id=target_id,
        idempotency_key="durable-wins",
        request_hash="c" * 64,
        response_status=201,
        response_body={"ok": True},
    )
    mock_db = Mock()
    mock_db.execute.return_value.scalar_one_or_none.return_value = record
    with patch("app.services.idempotency._find_legacy_inventory_evidence") as legacy_spy:
        res = get_operation_outcome(
            mock_db,
            actor_id=actor_id,
            operation="stock_receipt",
            idempotency_key="durable-wins",
            target_id=target_id,
        )
    assert res["outcome"] == "committed"
    legacy_spy.assert_not_called()


def test_service_rejects_invalid_operation_and_wrong_target_type() -> None:
    mock_db = Mock()
    with pytest.raises(ValidationError, match="Unsupported"):
        get_operation_outcome(
            mock_db,
            actor_id=uuid.uuid4(),
            operation="unknown_op",
            idempotency_key="k",
            target_id=uuid.uuid4(),
        )

    actor_id = uuid.uuid4()
    target_id = uuid.uuid4()
    wrong_type_record = IdempotencyRecord(
        id=uuid.uuid4(),
        actor_id=actor_id,
        operation="asset_retire",
        target_type="resource",
        target_id=target_id,
        idempotency_key="k",
        request_hash="d" * 64,
        response_status=200,
        response_body={},
    )
    mock_db.execute.return_value.scalar_one_or_none.return_value = wrong_type_record
    with pytest.raises(ConflictError, match="does not match"):
        get_operation_outcome(
            mock_db,
            actor_id=actor_id,
            operation="asset_retire",
            idempotency_key="k",
            target_id=target_id,
        )


def test_recovery_after_deactivation_and_retirement_and_legacy_ambiguity() -> None:
    actor_id = uuid.uuid4()
    target_id = uuid.uuid4()
    mock_db = Mock()
    # Two ambiguous legacy matches still report legacy_reconciliation_required.
    mock_db.execute.return_value.scalar_one_or_none.return_value = None
    mock_db.execute.return_value.scalars.return_value.all.return_value = [target_id, uuid.uuid4()]
    res = get_operation_outcome(
        mock_db,
        actor_id=actor_id,
        operation="asset_register",
        idempotency_key="ambig-key",
        target_id=target_id,
    )
    assert res["outcome"] == "legacy_reconciliation_required"
    assert res["original_response"] is None

    # Durable committed snapshot for retired asset / deactivated resource stays recoverable.
    deactivated_record = IdempotencyRecord(
        id=uuid.uuid4(),
        actor_id=actor_id,
        operation="stock_receipt",
        target_type="resource",
        target_id=target_id,
        idempotency_key="before-deact",
        request_hash="e" * 64,
        response_status=201,
        response_body={"resource": {"id": str(target_id), "is_active": True}},
    )
    mock_db.execute.return_value.scalar_one_or_none.return_value = deactivated_record
    res2 = get_operation_outcome(
        mock_db,
        actor_id=actor_id,
        operation="stock_receipt",
        idempotency_key="before-deact",
        target_id=target_id,
    )
    assert res2["outcome"] == "committed"
    assert res2["original_response"] == {"resource": {"id": str(target_id), "is_active": True}}
