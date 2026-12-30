"""Revision validation, replay compatibility and request parsing precedence."""

import sys
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
from app.api import inventory
from app.api.deps import get_current_session, get_current_user
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import hash_token
from app.services import resources
from app.services.errors import ValidationError
from app.services.idempotency import parse_revision
from fastapi.testclient import TestClient

TARGET = UUID(int=1)
MAX_REVISION = (1 << 63) - 1
PREFIX = f"/api/v1/inventory/resources/{TARGET}"
HEADERS = {"X-CSRF-Token": "revision-test", "Idempotency-Key": "revision-test"}
OPERATIONS = {
    "receipts": (
        {"quantity": "1"},
        "4ae3afbf51628c5c29b373e0634fd1603b59f8f9d364740aeea5b1067a39579c",
    ),
    "adjustments": (
        {"movement_type": "admin_correction", "quantity_delta": "1"},
        "9e9f7e8b21fcddbb5f3caca81666dca13160fabb6b33c8dd1a2d233bf94b911f",
    ),
    "physical-counts": (
        {"counted_quantity": "1"},
        "7f1dee0388133c673e33acf5cad68bad037356548124e0f4a78e448fc6aa3e60",
    ),
}


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        (0, 0),
        (42, 42),
        ("000", 0),
        (" \t00042\n", 42),
        ("\u0660\u0664\u0662", 42),
        ("\uff10\uff14\uff12", 42),
        (" 0\u0664\uff12 ", 42),
        ("\U0001d7d2\U0001d7d0", 42),
        (MAX_REVISION, MAX_REVISION),
        (str(MAX_REVISION), MAX_REVISION),
        ("\u0660" * 100 + str(MAX_REVISION), MAX_REVISION),
    ],
)
def test_supported_decimal_revisions(raw, value):
    assert parse_revision(raw) == value


@pytest.mark.parametrize(
    "raw",
    [
        "",
        " \t",
        "-1",
        -1,
        "1.5",
        1.5,
        "+1",
        "1e2",
        "1_0",
        "1 0",
        "a",
        "\u00b2",
        "\u2163",
        "\u00bd",
        True,
        MAX_REVISION + 1,
        str(MAX_REVISION + 1),
        "9" * 5000,
    ],
)
def test_invalid_revisions(raw):
    with pytest.raises(ValidationError):
        parse_revision(raw)


def test_overlong_zero_padding_retains_parser_length_limit(monkeypatch):
    limit = sys.int_info.str_digits_check_threshold
    monkeypatch.setattr(sys, "get_int_max_str_digits", lambda: limit)
    assert parse_revision("\u0660" * (limit - 1) + "1") == 1
    with pytest.raises(ValidationError, match="too many digits"):
        parse_revision("\u0660" * limit + "1")


@pytest.fixture
def harness(monkeypatch):
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    from app.main import create_app

    db = Mock()
    settings = Settings(_env_file=None, environment="development")
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = lambda: db
    auth = Mock(
        return_value=SimpleNamespace(
            csrf_token_hash=hash_token(HEADERS["X-CSRF-Token"])
        )
    )
    app.dependency_overrides[get_current_session] = lambda: auth()
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=UUID(int=2))
    monkeypatch.setattr(
        "app.api.deps.AuthService.get_user_roles_and_permissions",
        lambda *a, **k: ([], {"inventory.read", "inventory.manage"}),
    )
    monkeypatch.setattr(resources, "require_active_user", Mock())
    hooks = SimpleNamespace(
        lookup=Mock(return_value=None),
        legacy=Mock(),
        audit=Mock(),
        store=Mock(),
        lock=Mock(),
    )
    monkeypatch.setattr(inventory, "lookup_idempotency_record", hooks.lookup)
    monkeypatch.setattr(inventory, "reject_legacy_inventory_duplicate", hooks.legacy)
    monkeypatch.setattr(inventory, "store_idempotency_record", hooks.store)
    monkeypatch.setattr(resources, "record_audit_log", hooks.audit)
    monkeypatch.setattr(resources, "lock_resources", hooks.lock)
    with TestClient(app) as client:
        yield client, db, auth, hooks


def _body(route, revision):
    return {
        **OPERATIONS[route][0],
        "reason": "Revision check",
        "expected_revision": revision,
    }


@pytest.mark.parametrize("route", OPERATIONS)
@pytest.mark.parametrize(
    "revision", ["\u00b2", "9" * 5000, str(MAX_REVISION + 1), MAX_REVISION + 1, "12.5"]
)
def test_rejected_revision_stops_before_lookup_and_mutation(harness, route, revision):
    client, db, _, hooks = harness
    response = client.post(
        f"{PREFIX}/{route}", json=_body(route, revision), headers=HEADERS
    )
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert isinstance(response.json()["detail"], str)
    for hook in (hooks.lookup, hooks.legacy, hooks.lock, hooks.audit, hooks.store):
        hook.assert_not_called()
    db.add.assert_not_called()
    db.flush.assert_not_called()
    db.commit.assert_not_called()


def _snapshot(route):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    resource = inventory.InventoryResourceResponse(
        id=TARGET,
        category_id=TARGET,
        sku="REV",
        name="Stock",
        resource_type="consumable",
        usage_mode="take_away",
        unit_of_measure="unit",
        on_hand_qty=1,
        available_qty=1,
        reserved_qty=0,
        allocated_qty=0,
        unavailable_qty=0,
        low_stock_threshold=0,
        inventory_revision="42" if route == "physical-counts" else "43",
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    if route == "physical-counts":
        result = inventory.PhysicalCountResponse(resource=resource, no_change=True)
    else:
        balances = {
            f"{name}_{when}": 0
            for name in ("reserved", "allocated", "unavailable")
            for when in ("before", "after")
        }
        movement = inventory.InventoryMovementResponse(
            id=UUID(int=3),
            resource_id=TARGET,
            resource_type="consumable",
            movement_type="stock_receipt"
            if route == "receipts"
            else "admin_correction",
            quantity=1,
            on_hand_before=0,
            on_hand_after=1,
            actor_id=UUID(int=2),
            reason="Revision check",
            created_at=now,
            **balances,
        )
        result = inventory.StockOperationResponse(resource=resource, movement=movement)
    return result.model_dump(mode="json")


@pytest.mark.parametrize("route", OPERATIONS)
def test_historical_unicode_revision_replay_keeps_fingerprint(harness, route):
    client, db, _, hooks = harness
    snapshot = _snapshot(route)
    digest = OPERATIONS[route][1]

    def historical_lookup(*args, request_hash, **kwargs):
        assert request_hash == digest
        return SimpleNamespace(response_body=snapshot)

    hooks.lookup.side_effect = historical_lookup
    for revision in (" 0\u0664\uff12 ", "00042", 42):
        response = client.post(
            f"{PREFIX}/{route}", json=_body(route, revision), headers=HEADERS
        )
        assert response.status_code == 200
        assert response.json() == {**snapshot, "replayed": True}
    assert hooks.lookup.call_count == 3
    for hook in (hooks.legacy, hooks.lock, hooks.audit, hooks.store):
        hook.assert_not_called()
    db.add.assert_not_called()


@pytest.mark.parametrize("route", OPERATIONS)
def test_valid_max_and_other_stale_revisions_still_conflict(harness, route):
    client, db, _, hooks = harness
    hooks.lock.return_value = {
        TARGET: SimpleNamespace(
            id=TARGET,
            is_active=True,
            resource_type="consumable",
            inventory_revision=43,
        )
    }
    for rev in ("42", str(MAX_REVISION)):
        response = client.post(
            f"{PREFIX}/{route}", json=_body(route, rev), headers=HEADERS
        )
        assert response.status_code == 409
        assert response.json()["code"] == "STALE_INVENTORY_REVISION"
    assert hooks.lock.call_count == 2
    hooks.audit.assert_not_called()
    hooks.store.assert_not_called()
    db.add.assert_not_called()
    db.commit.assert_not_called()


@pytest.mark.parametrize("route", OPERATIONS)
def test_malformed_json_precedes_session_and_csrf(harness, route):
    client, _, auth, hooks = harness
    response = client.post(
        f"{PREFIX}/{route}",
        content=b'{"expected_revision":',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert response.json()["detail"][0]["type"] == "json_invalid"
    auth.assert_not_called()
    hooks.lookup.assert_not_called()


@pytest.mark.parametrize("route", OPERATIONS)
def test_missing_csrf_precedes_validation_of_parsed_fields(harness, route):
    client, _, auth, hooks = harness
    response = client.post(f"{PREFIX}/{route}", json=_body(route, []))
    assert response.status_code == 403
    assert response.json() == {"detail": "Missing CSRF token.", "code": "CSRF_INVALID"}
    auth.assert_called_once()
    hooks.lookup.assert_not_called()
