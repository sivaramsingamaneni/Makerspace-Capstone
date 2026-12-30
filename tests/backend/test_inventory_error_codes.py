"""Focused DB-independent unit tests for Phase 4.6.2A W04 additive stable error codes.

Covers flat ``{"detail": ..., "code": ...}`` envelope, validation array preservation,
header preservation (``Cache-Control: no-store``), RBAC/CSRF/Origin distinctions,
all candidate error codes, W10/W11 compatibility, ``IntegrityError`` narrowing, and
non-inventory route preservation (no PostgreSQL connection).
"""

import uuid
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from app.api.deps import (
    get_current_session,
    get_current_user,
    require_csrf,
    validate_origin_header,
)
from app.api.inventory import _integrity_http_error, _map_cat_err
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.permissions import PERM_INVENTORY_MANAGE, PERM_INVENTORY_READ
from app.core.security import hash_token
from app.main import create_app
from app.models.identity import User, UserSession
from app.models.inventory import IdempotencyRecord
from app.services.errors import (
    ERR_CATEGORY_CYCLE,
    ERR_CATEGORY_DEPENDENCY,
    ERR_CSRF_INVALID,
    ERR_DUPLICATE_IDENTIFIER,
    ERR_IDEMPOTENCY_KEY_REUSED,
    ERR_INACTIVE_RESOURCE,
    ERR_INSUFFICIENT_STOCK,
    ERR_LEGACY_RECONCILIATION_REQUIRED,
    ERR_LIFECYCLE_CONFLICT,
    ERR_ORIGIN_REJECTED,
    ERR_PERMISSION_DENIED,
    ERR_STALE_INVENTORY_REVISION,
    ERR_UNIT_IMMUTABLE,
    ERR_VALIDATION_ERROR,
    CodedHTTPException,
    ConflictError,
    DuplicateOperationError,
    InsufficientStockError,
    NotFoundError,
    ValidationError,
)
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from starlette.requests import Request


def _make_user(user_id: uuid.UUID | None = None) -> User:
    user = Mock(spec=User)
    user.id = user_id or uuid.uuid4()
    user.is_active = True
    return user


def _make_session(user_id: uuid.UUID, csrf_token: str = "valid-csrf") -> UserSession:
    sess = Mock(spec=UserSession)
    sess.user_id = user_id
    sess.csrf_token_hash = hash_token(csrf_token)
    return sess


def _make_client(
    *,
    user: User | None = None,
    session: UserSession | None = None,
    db: Mock | None = None,
    bypass_csrf: bool = False,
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
    if session is not None:
        app.dependency_overrides[get_current_session] = lambda: session
    if bypass_csrf:
        app.dependency_overrides[require_csrf] = lambda: None
    return TestClient(app), mock_db


def _perms_patch(perms: set[str]):
    return patch(
        "app.api.deps.AuthService.get_user_roles_and_permissions",
        side_effect=lambda _db, *, user_id: ([], perms),
    )


@pytest.mark.parametrize(
    ("exc", "expected_status", "expected_code"),
    [
        (InsufficientStockError("Not enough stock."), 409, ERR_INSUFFICIENT_STOCK),
        (DuplicateOperationError("Already recorded."), 409, ERR_IDEMPOTENCY_KEY_REUSED),
        (
            ConflictError("Stale revision.", code=ERR_STALE_INVENTORY_REVISION),
            409,
            ERR_STALE_INVENTORY_REVISION,
        ),
        (
            ConflictError("Legacy conflict.", code=ERR_LEGACY_RECONCILIATION_REQUIRED),
            409,
            ERR_LEGACY_RECONCILIATION_REQUIRED,
        ),
        (ConflictError("Inactive.", code=ERR_INACTIVE_RESOURCE), 409, ERR_INACTIVE_RESOURCE),
        (ConflictError("Lifecycle.", code=ERR_LIFECYCLE_CONFLICT), 409, ERR_LIFECYCLE_CONFLICT),
        (ConflictError("Duplicate.", code=ERR_DUPLICATE_IDENTIFIER), 409, ERR_DUPLICATE_IDENTIFIER),
        (ConflictError("Dependency.", code=ERR_CATEGORY_DEPENDENCY), 409, ERR_CATEGORY_DEPENDENCY),
        (ConflictError("Unit locked.", code=ERR_UNIT_IMMUTABLE), 409, ERR_UNIT_IMMUTABLE),
        (ValidationError("Cycle.", code=ERR_CATEGORY_CYCLE), 422, ERR_CATEGORY_CYCLE),
        (ValidationError("Invalid."), 422, ERR_VALIDATION_ERROR),
    ],
)
def test_map_cat_err_assigns_expected_coded_exception(exc, expected_status, expected_code) -> None:
    db = Mock()
    mapped = _map_cat_err(db, exc)
    db.rollback.assert_called_once()
    assert isinstance(mapped, CodedHTTPException)
    assert mapped.status_code == expected_status
    assert mapped.detail == str(exc)
    assert mapped.code == expected_code


def test_map_cat_err_preserves_plain_404_and_uncoded_409() -> None:
    db = Mock()
    nf = _map_cat_err(db, NotFoundError("Resource missing."))
    assert type(nf) is HTTPException
    assert nf.status_code == 404
    assert nf.detail == "Resource missing."

    generic = _map_cat_err(db, ConflictError("Generic conflict."))
    assert type(generic) is HTTPException
    assert generic.status_code == 409
    assert generic.detail == "Generic conflict."


def test_integrity_error_only_marks_allowlisted_unique_constraints() -> None:
    for cname in (
        "uq_resources_sku",
        "uq_resource_assets_asset_tag",
        "uq_resource_assets_serial_number",
        "uq_categories_slug",
    ):
        dup_exc = IntegrityError(
            "INSERT", {}, SimpleNamespace(sqlstate="23505", diag=SimpleNamespace(constraint_name=cname))
        )
        dup_http = _integrity_http_error(dup_exc, "Resource conflicts with an existing record.")
        assert isinstance(dup_http, CodedHTTPException)
        assert dup_http.status_code == 409
        assert dup_http.code == ERR_DUPLICATE_IDENTIFIER
        assert cname not in str(dup_http.detail)

    unknown_uq = IntegrityError(
        "INSERT",
        {},
        SimpleNamespace(sqlstate="23505", diag=SimpleNamespace(constraint_name="uq_other_constraint")),
    )
    unknown_http = _integrity_http_error(unknown_uq, "Resource conflicts with an existing record.")
    assert type(unknown_http) is HTTPException
    assert unknown_http.status_code == 409
    assert not hasattr(unknown_http, "code")

    fk_exc = IntegrityError(
        "INSERT", {}, SimpleNamespace(sqlstate="23503", diag=SimpleNamespace(constraint_name="fk_x"))
    )
    fk_http = _integrity_http_error(fk_exc, "Resource conflicts with an existing record.")
    assert type(fk_http) is HTTPException
    assert fk_http.status_code == 409
    assert not hasattr(fk_http, "code")


def test_inventory_path_boundary_excludes_sibling_prefix() -> None:
    from app.api.deps import _is_inventory_path

    def _req(path: str) -> Request:
        return Request({"type": "http", "method": "GET", "path": path, "headers": []})

    assert _is_inventory_path(_req("/api/v1/inventory")) is True
    assert _is_inventory_path(_req("/api/v1/inventory/resources")) is True
    assert _is_inventory_path(_req("/api/v1/inventory-other/resources")) is False
    assert _is_inventory_path(_req("/api/v1/projects")) is False


def test_inventory_403_distinguishes_permission_csrf_and_origin() -> None:
    user = _make_user()
    sess = _make_session(user.id, csrf_token="good-csrf")
    client, _ = _make_client(user=user, session=sess)

    # Permission denial -> PERMISSION_DENIED
    with _perms_patch(set()):
        r_perm = client.get(
            "/api/v1/inventory/resources",
            headers={"Origin": "http://localhost:5173"},
        )
    assert r_perm.status_code == 403
    assert r_perm.json() == {"detail": "Insufficient permissions.", "code": ERR_PERMISSION_DENIED}

    # Missing / invalid CSRF on inventory mutation -> CSRF_INVALID
    with _perms_patch({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE}):
        r_csrf = client.post(
            f"/api/v1/inventory/resources/{uuid.uuid4()}/receipts",
            json={"quantity": "1", "reason": "test"},
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": "wrong"},
        )
    assert r_csrf.status_code == 403
    assert r_csrf.json() == {"detail": "Invalid CSRF token.", "code": ERR_CSRF_INVALID}

    # Disallowed Origin on inventory mutation -> ORIGIN_REJECTED
    with _perms_patch({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE}):
        r_origin = client.post(
            f"/api/v1/inventory/resources/{uuid.uuid4()}/receipts",
            json={"quantity": "1", "reason": "test"},
            headers={"Origin": "https://evil.example", "X-CSRF-Token": "good-csrf"},
        )
    assert r_origin.status_code == 403
    assert r_origin.json() == {"detail": "Origin not allowed.", "code": ERR_ORIGIN_REJECTED}


def test_non_inventory_origin_and_validation_remain_uncoded() -> None:
    # Non-inventory Origin rejection remains plain HTTPException (no code).
    req = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/auth/login",
            "headers": [(b"origin", b"https://evil.example")],
        }
    )
    settings = Settings(_env_file=None, environment="development")
    with pytest.raises(HTTPException) as exc_info:
        validate_origin_header(req, settings)
    assert type(exc_info.value) is HTTPException
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Origin not allowed."

    # Non-inventory validation error keeps default FastAPI {"detail": [...]} without "code".
    user = _make_user()
    client, _ = _make_client(user=user)
    with _perms_patch({"projects.read"}):
        r = client.get("/api/v1/projects?limit=0")
    assert r.status_code == 422
    body = r.json()
    assert isinstance(body["detail"], list)
    assert "code" not in body


def test_inventory_validation_array_preserves_detail_and_adds_code() -> None:
    user = _make_user()
    client, _ = _make_client(user=user)
    with _perms_patch({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE}):
        resp = client.get(
            "/api/v1/inventory/operations/stock_receipt/outcome",
            params={"target_id": "not-a-uuid"},
            headers={"Idempotency-Key": "k"},
        )
    assert resp.status_code == 422
    assert resp.headers.get("cache-control") == "no-store"
    body = resp.json()
    assert isinstance(body["detail"], list)
    assert body["code"] == ERR_VALIDATION_ERROR


def test_w11_target_mismatch_adds_code_with_no_store_and_no_disclosure() -> None:
    user = _make_user()
    real_target = uuid.uuid4()
    wrong_target = uuid.uuid4()
    rec = IdempotencyRecord(
        id=uuid.uuid4(),
        actor_id=user.id,
        operation="stock_receipt",
        target_type="resource",
        target_id=real_target,
        idempotency_key="w04-w11-k",
        request_hash="f" * 64,
        response_status=201,
        response_body={"secret": "never-expose"},
    )
    mock_db = Mock()
    mock_db.execute.return_value.scalar_one_or_none.return_value = rec
    client, _ = _make_client(user=user, db=mock_db)

    with _perms_patch({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE}):
        resp = client.get(
            "/api/v1/inventory/operations/stock_receipt/outcome",
            params={"target_id": str(wrong_target)},
            headers={"Idempotency-Key": "w04-w11-k"},
        )
    assert resp.status_code == 409
    assert resp.headers.get("cache-control") == "no-store"
    assert resp.json() == {
        "detail": "Idempotency key does not match the requested target.",
        "code": ERR_IDEMPOTENCY_KEY_REUSED,
    }
    assert str(real_target) not in resp.text
    assert "never-expose" not in resp.text


def test_w11_successful_outcomes_do_not_include_code_field() -> None:
    user = _make_user()
    target_id = uuid.uuid4()
    mock_db = Mock()
    mock_db.execute.return_value.scalar_one_or_none.return_value = None
    mock_db.execute.return_value.scalars.return_value.all.return_value = []
    client, _ = _make_client(user=user, db=mock_db)

    with _perms_patch({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE}):
        resp = client.get(
            "/api/v1/inventory/operations/stock_receipt/outcome",
            params={"target_id": str(target_id)},
            headers={"Idempotency-Key": "unknown-k"},
        )
    assert resp.status_code == 200
    assert resp.json()["outcome"] == "unknown"
    assert "code" not in resp.json()


def test_unauthenticated_401_on_inventory_has_no_optional_code() -> None:
    client, _ = _make_client(user=None)
    resp = client.get("/api/v1/inventory/resources")
    assert resp.status_code == 401
    assert "code" not in resp.json()


@pytest.mark.parametrize(
    ("sqlstate", "constraint", "expect_code"),
    [
        ("23505", "uq_resource_assets_asset_tag", ERR_DUPLICATE_IDENTIFIER),
        ("23505", "uq_resource_assets_serial_number", ERR_DUPLICATE_IDENTIFIER),
        ("23505", "uq_unexpected_constraint", None),
        ("23503", "fk_resource_assets_resource_id", None),
    ],
)
def test_recover_inventory_retry_fallback_maps_allowlisted_integrity_errors(
    sqlstate: str, constraint: str, expect_code: str | None
) -> None:
    from app.api.inventory import _recover_inventory_retry
    from app.schemas.workflows import AssetOperationResponse
    from fastapi import Response

    db = Mock()
    events: list[str] = []
    db.rollback.side_effect = lambda: events.append("rollback")

    def _lookup():
        events.append("lookup")

    exc = IntegrityError(
        "INSERT",
        {},
        SimpleNamespace(sqlstate=sqlstate, diag=SimpleNamespace(constraint_name=constraint)),
    )
    with pytest.raises(HTTPException) as exc_info:
        _recover_inventory_retry(
            db,
            _lookup,
            AssetOperationResponse,
            Response(),
            exc,
            "Asset conflicts with an existing record.",
        )

    assert events == ["rollback", "lookup"]
    err = exc_info.value
    assert err.status_code == 409
    assert err.detail == "Asset conflicts with an existing record."
    assert constraint not in str(err.detail)
    if expect_code is not None:
        assert isinstance(err, CodedHTTPException)
        assert err.code == expect_code
    else:
        assert type(err) is HTTPException


def test_recover_inventory_retry_prefers_durable_winner_over_integrity_error() -> None:
    from app.api.inventory import _recover_inventory_retry
    from app.schemas.workflows import StockOperationResponse
    from fastapi import Response

    db = Mock()
    events: list[str] = []
    db.rollback.side_effect = lambda: events.append("rollback")
    res_id = uuid.uuid4()
    mv_id = uuid.uuid4()
    cat_id = uuid.uuid4()
    actor_id = uuid.uuid4()
    now_iso = "2026-12-28T00:00:00Z"
    winner_body = {
        "resource": {
            "id": str(res_id),
            "category_id": str(cat_id),
            "name": "PLA",
            "sku": "PLA-1",
            "resource_type": "consumable",
            "usage_mode": "take_away",
            "unit_of_measure": "kg",
            "requires_approval": False,
            "on_hand_qty": "1.000",
            "reserved_qty": "0.000",
            "allocated_qty": "0.000",
            "unavailable_qty": "0.000",
            "available_qty": "1.000",
            "low_stock_threshold": "0.000",
            "inventory_revision": "1",
            "is_active": True,
            "created_at": now_iso,
            "updated_at": now_iso,
        },
        "movement": {
            "id": str(mv_id),
            "resource_id": str(res_id),
            "resource_type": "consumable",
            "movement_type": "stock_receipt",
            "quantity": "1.000",
            "on_hand_before": "0.000",
            "on_hand_after": "1.000",
            "reserved_before": "0.000",
            "reserved_after": "0.000",
            "allocated_before": "0.000",
            "allocated_after": "0.000",
            "unavailable_before": "0.000",
            "unavailable_after": "0.000",
            "actor_id": str(actor_id),
            "reason": "winner",
            "created_at": now_iso,
        },
        "replayed": False,
    }
    hit = IdempotencyRecord(
        id=uuid.uuid4(),
        actor_id=actor_id,
        operation="stock_receipt",
        target_type="resource",
        target_id=res_id,
        idempotency_key="k",
        request_hash="a" * 64,
        response_status=201,
        response_body=winner_body,
    )

    def _lookup():
        events.append("lookup")
        return hit

    resp = Response()
    exc = IntegrityError(
        "INSERT",
        {},
        SimpleNamespace(
            sqlstate="23505", diag=SimpleNamespace(constraint_name="uq_resource_assets_asset_tag")
        ),
    )
    replayed = _recover_inventory_retry(
        db, _lookup, StockOperationResponse, resp, exc, "Conflict."
    )
    assert events == ["rollback", "lookup"]
    db.commit.assert_called_once()
    assert resp.status_code == 200
    assert replayed.replayed is True
    assert str(replayed.movement.id) == str(mv_id)


@pytest.mark.parametrize("debug", [False, True])
def test_w11_unexpected_500_preserves_no_store_and_status_body(debug: bool) -> None:
    user = _make_user()
    app = create_app()
    app.debug = debug
    mock_db = Mock()
    dev_settings = Settings(_env_file=None, environment="development", debug=debug)
    app.dependency_overrides[get_db] = lambda: (yield mock_db)
    app.dependency_overrides[get_settings] = lambda: dev_settings
    app.dependency_overrides[get_current_user] = lambda: user

    client = TestClient(app, raise_server_exceptions=False)
    with (
        _perms_patch({PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE}),
        patch(
            "app.api.inventory.get_operation_outcome",
            side_effect=RuntimeError("boom-w11-500"),
        ),
    ):
        resp = client.get(
            "/api/v1/inventory/operations/stock_receipt/outcome",
            params={"target_id": str(uuid.uuid4())},
            headers={"Idempotency-Key": "k-500"},
        )
    assert resp.status_code == 500
    assert resp.headers.get("cache-control") == "no-store"
    if not debug:
        assert resp.text == "Internal Server Error"
        assert "boom-w11-500" not in resp.text
    else:
        assert "boom-w11-500" in resp.text

    # Unrelated endpoint 500 does not receive W11 no-store header.
    with (
        patch("app.api.inventory.ResourceService.list_resources", side_effect=RuntimeError("x")),
        _perms_patch({PERM_INVENTORY_READ}),
    ):
        other = client.get("/api/v1/inventory/resources")
    assert other.status_code == 500
    assert other.headers.get("cache-control") != "no-store"
    assert other.text == ("Internal Server Error" if not debug else other.text)
